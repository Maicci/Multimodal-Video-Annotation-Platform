"""Administrator-only processing controls and automatic outputs."""
import os
from uuid import UUID, uuid4

import psycopg
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request
from app.api.dependencies import Connection, CurrentUser
from app.repositories.analysis_jobs import enqueue_analysis
from app.services.transcription import run_transcription
from app.services.automatic_summary import run_automatic_summary, summary_source

router = APIRouter(tags=["processing"])


def require_admin(user):
    if user["role"] != "administrator":
        raise HTTPException(403, "Administrator role required")


def lock_video_for_job(connection, video_id, *, require_playback=True):
    # Serialize job scheduling with deletion's FOR UPDATE lock on the same video.
    video = connection.execute(
        "SELECT processing_status FROM videos WHERE id = %s FOR KEY SHARE", (video_id,)
    ).fetchone()
    if video is None:
        raise HTTPException(404, "Video not found")
    if require_playback and video["processing_status"] != "COMPLETED":
        raise HTTPException(409, "Wait for video processing to complete first")


@router.post("/api/videos/{video_id}/analysis", status_code=202)
def start_analysis(video_id: UUID, connection: Connection, user: CurrentUser):
    require_admin(user)
    with connection:
        lock_video_for_job(connection, video_id)
        job = enqueue_analysis(connection, str(video_id), retry_failed=True)
        if job is None:
            raise HTTPException(409, "Analysis or transcription is already queued or running")
        return job


def existing_analysis_transcript(connection, video_id):
    analysis = connection.execute("""
        SELECT * FROM processing_jobs
        WHERE video_id = %s AND job_type = 'multimodal'
        ORDER BY COALESCE(result #>> '{transcripts,status}' = 'completed', false) DESC,
                 created_at DESC, id DESC LIMIT 1
    """, (video_id,)).fetchone()
    if analysis is None:
        return None
    if analysis["status"] in ("QUEUED", "RUNNING"):
        raise HTTPException(409, "Multimodal analysis is already queued or running")
    transcript = (analysis["result"] or {}).get("transcripts") or {}
    if transcript.get("status") == "skipped" and transcript.get("reason") == "No audio stream":
        raise HTTPException(409, "The video has no audio stream to transcribe")
    if transcript.get("status") != "completed" or not isinstance(transcript.get("segments"), list):
        return None

    return transcript_view(analysis)


@router.post("/api/videos/{video_id}/transcription", status_code=202)
def start(video_id: UUID, request: Request, connection: Connection,
          user: CurrentUser, tasks: BackgroundTasks):
    require_admin(user)
    job_id = str(uuid4())
    try:
        with connection:
            lock_video_for_job(connection, video_id)
            existing = existing_analysis_transcript(connection, video_id)
            if existing is not None:
                return existing
            job = connection.execute("""
                INSERT INTO processing_jobs (id, video_id, job_type, status, model)
                VALUES (%s, %s, 'transcription', 'QUEUED', %s)
                RETURNING id, video_id, job_type, status, model, created_at
            """, (job_id, str(video_id), os.getenv("WHISPER_MODEL", "tiny"))).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "Transcription is already queued or running")
    tasks.add_task(run_transcription, request.app.state.settings.database_url, job_id)
    return job


@router.post("/api/videos/{video_id}/automatic-summary", status_code=202)
def start_automatic_summary(video_id: UUID, request: Request, connection: Connection,
                            user: CurrentUser, tasks: BackgroundTasks):
    require_admin(user)
    job_id = str(uuid4())
    try:
        with connection:
            lock_video_for_job(connection, video_id, require_playback=False)
            source = summary_source(connection, video_id)
            if source is None:
                raise HTTPException(409, "A completed transcript containing speech is required")
            job = connection.execute("""
                INSERT INTO processing_jobs (id, video_id, job_type, status, model, result)
                VALUES (%s, %s, 'automatic_summary', 'QUEUED', 'automatic-summary',
                        jsonb_build_object('source_job_id', %s::uuid))
                RETURNING id, video_id, job_type, status, model, created_at, result->>'source_job_id' AS source_job_id
            """, (job_id, str(video_id), source["id"])).fetchone()
    except psycopg.errors.UniqueViolation:
        raise HTTPException(409, "An automatic summary is already queued or running")

    tasks.add_task(run_automatic_summary, request.app.state.settings.database_url, job_id)
    return job


@router.get("/api/processing/jobs/{job_id}")
def get_job(job_id: UUID, connection: Connection, user: CurrentUser):
    require_admin(user)
    job = connection.execute("SELECT * FROM processing_jobs WHERE id = %s", (str(job_id),)).fetchone()
    if job is None:
        raise HTTPException(404, "Processing job not found")
    if job["job_type"] == "multimodal" and job["result"]:
        transcript = job["result"].get("transcripts") or {}
        if transcript.get("status") == "completed" and isinstance(transcript.get("segments"), list):
            # Compatibility for existing transcription clients polling the returned job ID.
            job["result"].update(segments=transcript["segments"], language=transcript.get("language"))
    return job


@router.get("/api/processing/jobs/{job_id}/transcript")
def get_transcript(job_id: UUID, connection: Connection, user: CurrentUser):
    return transcript_view(get_job(job_id, connection, user))


def transcript_view(job):
    if job["job_type"] == "transcription":
        return job
    if job["job_type"] != "multimodal":
        raise HTTPException(404, "This job does not produce a transcript")
    stage = (job["result"] or {}).get("transcripts") or {}
    if stage.get("status") == "completed" and isinstance(stage.get("segments"), list):
        return {**job, "status": "COMPLETED", "result": stage, "model": stage.get("model"), "error": None}
    if job["status"] in ("QUEUED", "RUNNING"):
        return {**job, "result": None}
    return {**job, "status": "FAILED", "result": None,
            "error": stage.get("reason") or stage.get("error") or job["error"] or "Transcript unavailable"}
