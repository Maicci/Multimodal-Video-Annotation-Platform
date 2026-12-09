"""Schedule durable ML work and select the job state shown to administrators."""

import os
from typing import Any
from uuid import uuid4

import psycopg


def enqueue_analysis(connection: psycopg.Connection, video_id: str) -> dict[str, Any] | None:
    """Insert a worker job in the caller's transaction, or return None if busy.

    The upload path commits this row together with playback readiness. The
    unique active-job index also arbitrates concurrent backfill/retry requests.
    """
    return connection.execute("""
        INSERT INTO processing_jobs (id, video_id, job_type, status, model)
        VALUES (%s, %s, 'multimodal', 'QUEUED', %s)
        ON CONFLICT DO NOTHING
        RETURNING id, video_id, job_type, status, model, created_at
    """, (uuid4(), video_id, os.getenv("WHISPER_MODEL", "tiny"))).fetchone()


def admin_job_statuses(connection: psycopg.Connection) -> tuple[dict, dict]:
    """Return latest analysis attempts and preferred transcription jobs by video.

    A retry or a failed visual stage must not hide a previously usable
    transcript. If none exists, show the latest standalone Whisper attempt.
    """
    analyses = connection.execute("""
        SELECT DISTINCT ON (video_id) video_id, id, status, error
        FROM processing_jobs WHERE job_type = 'multimodal'
        ORDER BY video_id, created_at DESC, id DESC
    """)
    analysis_by_video = {str(row["video_id"]): row for row in analyses}
    transcripts = connection.execute("""
        SELECT DISTINCT ON (video_id) video_id, id,
            CASE WHEN job_type = 'multimodal' THEN 'COMPLETED' ELSE status END AS status,
            CASE WHEN job_type = 'transcription' THEN error END AS error
        FROM processing_jobs
        WHERE job_type = 'transcription' OR
              (job_type = 'multimodal' AND result #>> '{transcripts,status}' = 'completed')
        ORDER BY video_id, (job_type = 'multimodal' OR
            (status = 'COMPLETED' AND result IS NOT NULL)) DESC, created_at DESC, id DESC
    """)
    return analysis_by_video, {str(row["video_id"]): row for row in transcripts}
