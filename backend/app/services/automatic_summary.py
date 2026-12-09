"""Persisted automatic whole-video summary worker."""

from __future__ import annotations

from threading import Lock

from psycopg.types.json import Jsonb

from app.db.database import Database
from app.services.automatic_summary_service import build_automatic_summaries

_worker_lock = Lock()


def run_automatic_summary(database_url: str, job_id: str) -> None:
    with _worker_lock:
        _run_automatic_summary(database_url, job_id)


def _run_automatic_summary(database_url: str, job_id: str) -> None:
    database = Database(database_url)
    with database.connect() as connection:
        job = connection.execute("""
            UPDATE processing_jobs SET status = 'RUNNING', started_at = CURRENT_TIMESTAMP
            WHERE id = %s AND status = 'QUEUED'
            RETURNING video_id
        """, (job_id,)).fetchone()
        if job is None:
            return
        video_id = job["video_id"]
        transcription = connection.execute("""
            SELECT result
            FROM processing_jobs
            WHERE video_id = %s AND status = 'COMPLETED'
              AND result IS NOT NULL AND result ? 'segments'
            ORDER BY finished_at DESC, created_at DESC
            LIMIT 1
        """, (video_id,)).fetchone()

    try:
        if transcription is None:
            raise ValueError("Run transcription before generating automatic summaries.")
        transcript = transcription["result"]
        segments = transcript.get("segments", []) if isinstance(transcript, dict) else []
        result = build_automatic_summaries(segments)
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
