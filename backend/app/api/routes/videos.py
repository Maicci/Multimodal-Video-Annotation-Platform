"""Authenticated video upload route."""

from __future__ import annotations

import logging
import psycopg
import hashlib
from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import Form, APIRouter, BackgroundTasks, Depends, File, UploadFile
from fastapi.responses import JSONResponse, Response

from app.api.dependencies import Connection, CurrentUser, get_settings
from app.core.config import Settings
from app.api.video_access import require_video_access, create_media_token
from app.repositories.analysis_jobs import admin_job_statuses
from app.repositories.video_repository import (
    VideoProcessingBusy,
    create_video,
    delete_video,
    upload_conflict,
    list_videos,
)
from app.db.models.video import ProtocolGroup
from app.schemas.video import VideoListItem, VideoProtocol, VideoUploadResponse
from app.services.video_metadata import (
    InvalidVideoError,
    VideoMetadataError,
    extract_video_metadata,
)
from app.services.video_processing import process_video
from app.services.video_storage import (
    VideoTooLargeError,
    remove_stored_video,
    remove_video_files,
    store_video,
)

logger = logging.getLogger(__name__)
VIDEO_TYPES = {".mp4": "video/mp4", ".mov": "video/quicktime"}

router = APIRouter(prefix="/api/videos", tags=["videos"])


def _error(status_code: int, error: str, **extra: object) -> JSONResponse:
    return JSONResponse(
        status_code=status_code,
        content={"error": error, **extra},
    )

def _sha256_of_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()

@router.get("", response_model=list[VideoListItem])
def list_all_videos(
    connection: Connection,
    user: CurrentUser,
) -> list[VideoListItem]:
    videos = list_videos(connection)
    if user["role"] == "annotator":
        assigned = {str(row["video_id"]) for row in connection.execute(
            "SELECT video_id FROM video_assignments WHERE user_id = %s", (str(user["id"]),)
        ).fetchall()}
        videos = [video for video in videos if str(video.id) in assigned]
    analyses, transcripts = {}, {}
    if user["role"] == "administrator":
        analyses, transcripts = admin_job_statuses(connection)
    return [
        VideoListItem(
            id=UUID(v.id),
            title=v.title,
            filename=v.original_filename,
            protocol_group=v.protocol_group,
            size_bytes=v.file_size_bytes,
            status=v.processing_status,
            uploaded_at=v.upload_time,
            duration=v.duration_seconds,
            processing_error=v.processing_error if user["role"] == "administrator" else None,
            analysis_status=analyses.get(v.id, {}).get("status"),
            analysis_error=analyses.get(v.id, {}).get("error"),
            analysis_job_id=analyses.get(v.id, {}).get("id"),
            analysis_stages=analyses.get(v.id, {}).get("stages"),
            transcription_status=transcripts.get(v.id, {}).get("status"),
            transcription_error=transcripts.get(v.id, {}).get("error"),
            transcription_job_id=transcripts.get(v.id, {}).get("id"),
        )
        for v in videos
    ]

@router.patch("/{video_id}/protocol-group", response_model=None)
def set_protocol_group(video_id: UUID, payload: VideoProtocol, connection: Connection, user: CurrentUser) -> Response:
    if user["role"] != "administrator":
        return _error(403, "Administrator role required")
    with connection:
        updated = connection.execute(
            "UPDATE videos SET protocol_group = %s, updated_at = CURRENT_TIMESTAMP WHERE id = %s",
            (payload.protocol_group, video_id),
        )
        if not updated.rowcount:
            return _error(404, "Video not found")
    return Response(status_code=204)


@router.delete(
    "/{video_id}",
    status_code=204,
    response_model=None,
    responses={
        403: {"description": "Administrator role required"},
        404: {"description": "Video not found"},
        409: {"description": "Video still has related data"},
    },
)
def remove_video(
    video_id: UUID,
    connection: Connection,
    user: CurrentUser,
) -> Response:
    if user.get("role") != "administrator":
        return _error(403, "Administrator role required")

    try:
        video = delete_video(connection, str(video_id))
    except VideoProcessingBusy:
        return _error(409, "Wait for processing to finish before deleting this video")
    except psycopg.errors.ForeignKeyViolation:
        return _error(409, "Video still has related data")
    except psycopg.Error:
        logger.exception("Could not delete video %s", video_id)
        return _error(500, "Database failure")

    if video is None:
        return _error(404, "Video not found")

    remove_video_files(Path(video.storage_path), video_id)
    return Response(status_code=204)

@router.post(
    "/upload",
    status_code=201,
    response_model=VideoUploadResponse,
    responses={
        401: {"description": "Authentication required"},
        409: {"description": "Duplicate content or an existing filename requiring a decision"},
        413: {"description": "File too large"},
        415: {"description": "Unsupported video format"},
        422: {"description": "Invalid video content"},
        500: {"description": "Storage, metadata, or database failure"},
    },
)


def upload_video(
    background_tasks: BackgroundTasks,
    upload: Annotated[UploadFile, File()],
    connection: Connection,
    user: CurrentUser,
    settings: Annotated[Settings, Depends(get_settings)],
    title: Annotated[str | None, Form()] = None,
    protocol_group: Annotated[ProtocolGroup, Form()] = "individual",
    filename_action: Annotated[Literal["keep_both"] | None, Form()] = None,
) -> VideoUploadResponse | JSONResponse:

    if user["role"] != "administrator":
        return _error(403, "Administrator role required")

    # Check filename
    filename = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]

    if not filename or not filename.isprintable() or len(filename.encode("utf-8")) > 255 or filename in {".", ".."}:
        return _error(400, "A valid filename is required")

    mime_type = VIDEO_TYPES.get(Path(filename).suffix.lower())
    if mime_type is None:
        return _error(415, "Unsupported video format")

    title = (title or "").strip() or None
    if title and len(title) > 120:
        return _error(422, "Name must be 120 characters or fewer")


    # Store the video
    storage_directory = settings.video_storage_path

    if storage_directory is None:
        storage_directory = (
            Path(__file__).resolve().parents[3]
            / "storage"
            / "videos"
            / "original"
        )

    try:
        stored_video = store_video(
            upload.file,
            original_filename=filename,
            storage_directory=storage_directory,
            max_size_bytes=settings.max_video_size_bytes,
        )
    except VideoTooLargeError:
        return _error(413, "File too large")
    except OSError:
        logger.exception("Could not store uploaded video %s", filename)
        return _error(500, "Storage failure")

    try:
        content_hash = _sha256_of_file(stored_video.path)
    except OSError:
        remove_stored_video(stored_video)
        logger.exception("Could not hash uploaded video %s", filename)
        return _error(500, "Storage failure")

    try:
        conflict = upload_conflict(connection, content_hash, filename, keep_both=filename_action == "keep_both")
    except psycopg.Error:
        remove_stored_video(stored_video)
        logger.exception("Could not check the upload for duplicates")
        return _error(500, "Database failure")
    if conflict:
        remove_stored_video(stored_video)
        code, existing_id = conflict
        message = ("Another video has this filename. Skip the upload or keep both videos."
                   if code == "filename_conflict" else "This video has already been uploaded")
        return _error(409, message, code=code, video_id=existing_id, action_required=True)

    # Extract metadata
    try:
        metadata = extract_video_metadata(stored_video.path)
    except InvalidVideoError:
        remove_stored_video(stored_video)
        return _error(422, "Upload a readable MP4 or MOV file with a video track")
    except VideoMetadataError:
        remove_stored_video(stored_video)
        return _error(500, "Metadata extraction failed")

    # Create database entry
    try:
        video = create_video(
            connection,
            original_filename=filename,
            title=title,
            uploader_id=str(user["id"]),
            mime_type=mime_type,
            stored_video=stored_video,
            metadata=metadata,
            content_hash=content_hash,
            protocol_group=protocol_group,
        )
    except psycopg.Error:
        remove_stored_video(stored_video)
        logger.exception("Could not create database record for %s", filename)
        return _error(500, "Database failure")

    # Create path for frame timeline .npy file
    timeline_path = (
        storage_directory.parent
        / "timelines"
        / f"{Path(stored_video.filename).stem}.npy"
    )

    thumbnails_dir = (
    storage_directory.parent
    / "thumbnails"
    / Path(stored_video.filename).stem
    )

    # Start background processing job
    background_tasks.add_task(
        process_video,
        video.id,
        settings.database_url,
        stored_video.path,
        timeline_path,
        thumbnails_dir,
    )

    return VideoUploadResponse(
        id=UUID(video.id),
        filename=video.original_filename,
        status=video.processing_status,
        duration=video.duration_seconds,
    )


@router.post("/{video_id}/media-token")
def playback_token(video_id: UUID, connection: Connection, user: CurrentUser,
                   settings: Annotated[Settings, Depends(get_settings)]):
    require_video_access(connection, video_id, user)
    return {"token": create_media_token(video_id, user, settings), "expires_in": 300}
