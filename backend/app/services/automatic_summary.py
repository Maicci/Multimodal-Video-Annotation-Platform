"""Persisted automatic whole-video summary worker."""

from __future__ import annotations

from threading import Lock

from psycopg.types.json import Jsonb

from app.db.database import Database
from app.services.automatic_summary_service import build_automatic_summaries

_worker_lock = Lock()


def summary_source(connection, video_id, source_job_id=None):
    """Read the pinned transcript, or select the latest usable speech when queuing."""
    return connection.execute("""
        SELECT id, job_type, model, transcript FROM (
            SELECT id, job_type, model, finished_at, created_at,
                   CASE job_type WHEN 'multimodal' THEN result->'transcripts' ELSE result END AS transcript
            FROM processing_jobs WHERE video_id = %(video_id)s
            AND (%(source_id)s::uuid IS NULL OR id = %(source_id)s::uuid) AND (
                (job_type = 'transcription' AND status = 'COMPLETED') OR
                (job_type = 'multimodal' AND status IN ('COMPLETED', 'FAILED')
                 AND result->'transcripts'->>'status' = 'completed')
            )
        ) sources
        WHERE jsonb_typeof(transcript->'segments') = 'array' AND
              jsonb_path_exists(transcript, '$.segments[*].text ? (@.type() == "string" && @ like_regex "[[:alnum:]]")')
        ORDER BY finished_at DESC NULLS LAST, created_at DESC, id DESC LIMIT 1
    """, {"video_id": video_id, "source_id": source_job_id}).fetchone()


def run_automatic_summary(database_url: str, job_id: str) -> None:
    with _worker_lock:
        _run_automatic_summary(database_url, job_id)


def _run_automatic_summary(database_url: str, job_id: str) -> None:
    database = Database(database_url)
    with database.connect() as connection:
        job = connection.execute("""
            UPDATE processing_jobs SET status = 'RUNNING', started_at = CURRENT_TIMESTAMP
            WHERE id = %s AND job_type = 'automatic_summary' AND status = 'QUEUED'
            RETURNING video_id, result->>'source_job_id' AS source_job_id
        """, (job_id,)).fetchone()
        if job is None:
            return

    try:
        if not job["source_job_id"]:
            raise ValueError("The queued summary has no source transcript.")
        with database.connect() as connection:
            transcription = summary_source(connection, job["video_id"], job["source_job_id"])
        if transcription is None:
            raise ValueError("The selected source transcript is unavailable.")
        transcript = transcription["transcript"]
        result = build_automatic_summaries(transcript["segments"], language=transcript.get("language"))
        result.update(
            job_id=job_id,
            source_job_id=str(transcription["id"]),
            source_job_type=transcription["job_type"],
            source_model=transcript.get("model") or transcription["model"],
            source_language=transcript.get("language"),
        )
        with database.connect() as connection:
            connection.execute("""
                UPDATE processing_jobs SET status = 'COMPLETED', result = %s,
                    finished_at = CURRENT_TIMESTAMP
                WHERE id = %s AND status = 'RUNNING'
            """, (Jsonb(result), job_id))
    except Exception as error:
        message = f"{type(error).__name__}: {str(error)[:1000]}"
        with database.connect() as connection:
            connection.execute("""
                UPDATE processing_jobs SET status = 'FAILED', error = %s,
                    finished_at = CURRENT_TIMESTAMP
                WHERE id = %s AND status = 'RUNNING'
            """, (message, job_id))
