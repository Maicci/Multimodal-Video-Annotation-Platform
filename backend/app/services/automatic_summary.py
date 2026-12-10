"""Persisted automatic whole-video summary worker."""

from __future__ import annotations

from threading import Lock

from psycopg.types.json import Jsonb

from app.db.database import Database
from app.services.automatic_summary_service import build_automatic_summaries

_worker_lock = Lock()


def latest_summary_source(connection, video_id):
    """Find usable speech even if another stage of the same analysis failed."""
    return connection.execute("""
        SELECT id, transcript FROM (
            SELECT id, finished_at, created_at,
                   CASE job_type WHEN 'multimodal' THEN result->'transcripts' ELSE result END AS transcript
            FROM processing_jobs WHERE video_id = %s AND (
                (job_type = 'transcription' AND status = 'COMPLETED') OR
                (job_type = 'multimodal' AND status IN ('COMPLETED', 'FAILED')
                 AND result->'transcripts'->>'status' = 'completed')
            )
        ) sources
        WHERE jsonb_typeof(transcript->'segments') = 'array' AND transcript->'segments' <> '[]'::jsonb
        ORDER BY finished_at DESC NULLS LAST, created_at DESC, id DESC LIMIT 1
    """, (video_id,)).fetchone()


def run_automatic_summary(database_url: str, job_id: str) -> None:
    with _worker_lock:
        _run_automatic_summary(database_url, job_id)


def _run_automatic_summary(database_url: str, job_id: str) -> None:
    database = Database(database_url)
    with database.connect() as connection:
        job = connection.execute("""
            UPDATE processing_jobs SET status = 'RUNNING', started_at = CURRENT_TIMESTAMP
            WHERE id = %s AND job_type = 'automatic_summary' AND status = 'QUEUED'
            RETURNING video_id
        """, (job_id,)).fetchone()
        if job is None:
            return
        transcription = latest_summary_source(connection, job["video_id"])

    try:
        if transcription is None:
            raise ValueError("Run transcription before generating automatic summaries.")
        result = build_automatic_summaries(transcription["transcript"]["segments"])
        result["source_job_id"] = str(transcription["id"])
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
