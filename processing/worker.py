"""Consume persisted multimodal jobs with one CPU extractor per application schema."""

import json
import logging
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from backend.app.services.video_storage import analysis_directory

logger = logging.getLogger(__name__)


def acquire_worker(connection) -> bool:
    # The session lock survives the short transactions below and is released
    # automatically on disconnect. Only its new owner may reclaim RUNNING jobs.
    locked = connection.execute(
        "SELECT pg_try_advisory_lock(hashtextextended(current_schema() || '.annotation.multimodal.worker', 0)) AS acquired"
    ).fetchone()["acquired"]
    if locked:
        connection.execute("""
            UPDATE processing_jobs SET status = 'QUEUED', started_at = NULL
            WHERE job_type = 'multimodal' AND status = 'RUNNING'
        """)
    return locked


def claim_job(connection):
    """Claim the oldest ready job atomically without racing an admin deletion."""
    return connection.execute("""
        WITH candidate AS (
            SELECT j.id, v.storage_path, v.timeline_path, v.duration_seconds
            FROM processing_jobs j JOIN videos v ON v.id = j.video_id
            WHERE j.job_type = 'multimodal' AND j.status = 'QUEUED'
              AND v.processing_status = 'COMPLETED'
            ORDER BY j.created_at, j.id
            LIMIT 1 FOR UPDATE OF j SKIP LOCKED
        )
        UPDATE processing_jobs j SET status = 'RUNNING', started_at = CURRENT_TIMESTAMP
        FROM candidate c WHERE j.id = c.id
        RETURNING j.id, j.video_id, j.model, j.retry_of_job_id, c.storage_path, c.timeline_path, c.duration_seconds
    """).fetchone()


def _extract(job, staging: Path, timeout: int) -> dict:
    if not Path(job["storage_path"]).is_file():
        raise FileNotFoundError("source video")
    if not job["timeline_path"] or not Path(job["timeline_path"]).is_file():
        raise FileNotFoundError("frame timeline")
    command = [sys.executable, "-m", "processing.extract", str(job["video_id"]),
               job["storage_path"], job["timeline_path"], job["model"], str(staging)]
    if job["retry_of_job_id"] is not None:
        source = analysis_directory(job["storage_path"], job["video_id"], job["retry_of_job_id"])
        command.extend(["--retry-from", str(source)])
    if job["duration_seconds"] is not None:
        command.extend(["--duration", str(job["duration_seconds"])])
    subprocess.run(command, check=True, timeout=timeout)
    return json.loads((staging / "job.json").read_text(encoding="utf-8"))


def _publish(staging: Path, destination: Path, result: dict) -> None:
    """Replace each artifact on its own volume before its result becomes visible."""
    destination.mkdir(parents=True, exist_ok=True)
    names = ["processing.json"]
    if result["processing"]["artifacts"].get("waveform"):
        names.append("waveform.json")
    for name in names:
        # A retry may be recovering a partially written artifact from a crash.
        temporary = destination / (name + ".tmp")
        try:
            shutil.copyfile(staging / name, temporary)
            temporary.replace(destination / name)
        finally:
            temporary.unlink(missing_ok=True)


def process_job(connection, job, timeout: int) -> None:
    """Execute outside a database transaction, then publish under the job lock.

    The worker keeps its advisory lock on this same connection. If it loses
    the connection during inference, its private output cannot overwrite the
    replacement worker's result.
    """
    destination = analysis_directory(job["storage_path"], job["video_id"], job["id"])
    try:
        with tempfile.TemporaryDirectory(prefix="multimodal-job-") as directory:
            staging = Path(directory)
            result = _extract(job, staging, timeout)
            with connection.transaction():
                # If this session lost its lock, it cannot publish stale output.
                active = connection.execute("""
                    SELECT id FROM processing_jobs
                    WHERE id = %s AND job_type = 'multimodal' AND status = 'RUNNING'
                    FOR UPDATE
                """, (job["id"],)).fetchone()
                if active is None:
                    return
                _publish(staging, destination, result)
                processing = result["processing"]
                connection.execute("""
                    UPDATE processing_jobs SET status = %s, result = %s, error = %s,
                        finished_at = CURRENT_TIMESTAMP WHERE id = %s
                """, (processing["status"].upper(), Jsonb(result),
                      "; ".join(processing["errors"])[:1000] or None, job["id"]))
            return
    except subprocess.TimeoutExpired:
        message = "Extraction exceeded its time limit. Retry with a shorter video or increase ML_JOB_TIMEOUT_SECONDS."
    except FileNotFoundError:
        message = "The source, frame timeline or derived artifact is missing. Check video storage and retry."
    except subprocess.CalledProcessError:
        message = "Media extraction failed. Check the source, frame timeline and worker logs, then retry."
    except (OSError, ValueError):
        message = "Could not read or publish processing artifacts. Check worker storage and retry."
    logger.warning("Multimodal job %s failed: %s", job["id"], message)
    connection.execute("""
        UPDATE processing_jobs SET status = 'FAILED', error = %s, finished_at = CURRENT_TIMESTAMP
        WHERE id = %s AND job_type = 'multimodal' AND status = 'RUNNING'
    """, (message, job["id"]))


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    database_url = os.environ["DATABASE_URL"]
    timeout = int(os.getenv("ML_JOB_TIMEOUT_SECONDS", "3600"))
    if timeout <= 0:
        raise ValueError("ML_JOB_TIMEOUT_SECONDS must be positive")
    while True:
        try:
            with psycopg.connect(database_url, row_factory=dict_row, autocommit=True,
                                 connect_timeout=10) as connection:
                if acquire_worker(connection):
                    while True:
                        job = claim_job(connection)
                        if job is None:
                            time.sleep(2)
                        else:
                            process_job(connection, job, timeout)
        except psycopg.OperationalError:
            logger.warning("Lost the worker database connection. Reconnecting.")
        time.sleep(5)


if __name__ == "__main__":
    main()
