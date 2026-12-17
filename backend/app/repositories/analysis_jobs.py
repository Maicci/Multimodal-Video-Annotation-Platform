"""Schedule durable ML work and select the job state shown to administrators."""

import os
from typing import Any
from uuid import uuid4

import psycopg


def _stage_details(row: dict) -> dict | None:
    summary = row["stage_summary"]
    if not isinstance(summary, dict):
        return None
    reasons = row["stage_reasons"] if isinstance(row["stage_reasons"], dict) else {}
    reused = row["reused_stages"] if isinstance(row["reused_stages"], list) else []
    stages = {}
    for name in ("waveform", "pose", "gestures", "facial_expressions", "audio_features", "transcripts"):
        status = summary.get(name)
        if status not in ("completed", "failed", "skipped", "unavailable"):
            continue
        reason = reasons.get(name)
        stages[name] = {
            "status": status,
            "reason": reason[:240] if status != "completed" and isinstance(reason, str) else None,
            "reused": name in reused,
        }
    return stages or None


def enqueue_analysis(connection: psycopg.Connection, video_id: str, *, retry_failed: bool = False) -> dict[str, Any] | None:
    """Insert a worker job in the caller's transaction, or return None if busy.

    The upload path commits this row together with playback readiness. The
    unique active-job index also arbitrates concurrent backfill/retry requests.
    """
    source_id = None
    model = os.getenv("WHISPER_MODEL", "tiny")
    if retry_failed:
        # A later worker failure may have published nothing. Use the same
        # latest published attempt as the export, including for pre-upgrade jobs.
        published = connection.execute("""
            SELECT id, status, model FROM processing_jobs
            WHERE video_id = %s AND job_type = 'multimodal'
              AND status IN ('COMPLETED', 'FAILED') AND result IS NOT NULL
            ORDER BY created_at DESC, id DESC LIMIT 1
        """, (video_id,)).fetchone()
        if published and published["status"] == "FAILED":
            source_id = published["id"]
            model = published["model"]
    return connection.execute("""
        INSERT INTO processing_jobs (id, video_id, job_type, status, model, retry_of_job_id)
        VALUES (%s, %s, 'multimodal', 'QUEUED', %s, %s)
        ON CONFLICT DO NOTHING
        RETURNING id, video_id, job_type, status, model, created_at, retry_of_job_id
    """, (uuid4(), video_id, model, source_id)).fetchone()


def admin_job_statuses(connection: psycopg.Connection) -> tuple[dict, dict]:
    """Return latest analysis attempts and preferred transcription jobs by video.

    A retry or a failed visual stage must not hide a previously usable
    transcript. If none exists, show the latest standalone Whisper attempt.
    """
    analyses = connection.execute("""
        SELECT DISTINCT ON (video_id) video_id, id, status, error,
            result #> '{processing,stage_summary}' AS stage_summary,
            result #> '{processing,stage_reasons}' AS stage_reasons,
            result #> '{processing,reused_stages}' AS reused_stages
        FROM processing_jobs WHERE job_type = 'multimodal'
        ORDER BY video_id, created_at DESC, id DESC
    """)
    analysis_by_video = {str(row["video_id"]): {**row, "stages": _stage_details(row)} for row in analyses}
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
