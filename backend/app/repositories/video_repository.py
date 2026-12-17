"""Persistence operations for uploaded videos."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any
from uuid import uuid4

import psycopg

from app.db.models.video import ProtocolGroup, Video
from app.repositories.analysis_jobs import enqueue_analysis
from app.services.video_metadata import VideoMetadata
from app.services.video_storage import StoredVideo

# TODO queries need to be updated when the database structure is decided


_VIDEO_COLUMNS = """
    id, title, original_filename, stored_filename, storage_path, uploader_id,
    upload_time, file_size_bytes, mime_type, duration_seconds, width,
    height, fps, codec, processing_status, metadata_extracted, processing_error, protocol_group
"""

def _row_to_video(row: dict[str, Any]) -> Video:
    return Video(
        id=str(row["id"]),
        title=row["title"],
        original_filename=row["original_filename"],
        stored_filename=row["stored_filename"],
        storage_path=row["storage_path"],
        uploader_id=str(row["uploader_id"]),
        upload_time=row["upload_time"].isoformat(),
        file_size_bytes=row["file_size_bytes"],
        mime_type=row["mime_type"],
        duration_seconds=row["duration_seconds"],
        width=row["width"],
        height=row["height"],
        fps=row["fps"],
        codec=row["codec"],
        processing_status=row["processing_status"],
        metadata_extracted=row["metadata_extracted"],
        processing_error=row["processing_error"],
        protocol_group=row["protocol_group"],
    )

def upload_conflict(
    connection: psycopg.Connection[dict[str, Any]], content_hash: str, filename: str, *, keep_both: bool,
) -> tuple[str, str] | None:
    """Reserve both keys until insert. Identical bytes always take precedence."""
    # Separate advisory-lock namespaces and fixed ordering serialize concurrent
    # decisions while still allowing distinct versions of one source filename.
    connection.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))", (content_hash,))
    duplicate = connection.execute("SELECT id FROM videos WHERE content_hash = %s", (content_hash,)).fetchone()
    if duplicate:
        return "duplicate_content", str(duplicate["id"])
    connection.execute("SELECT pg_advisory_xact_lock(1, hashtext(%s))", (filename,))
    if not keep_both:
        existing = connection.execute(
            "SELECT id FROM videos WHERE original_filename = %s ORDER BY upload_time DESC, id DESC LIMIT 1",
            (filename,),
        ).fetchone()
        if existing:
            return "filename_conflict", str(existing["id"])
    return None

def find_video_by_id(
    connection: psycopg.Connection[dict[str, Any]],
    video_id: str,
) -> Video | None:
    row = connection.execute(
        f"SELECT {_VIDEO_COLUMNS} FROM videos WHERE id = %s",
        (video_id,),
    ).fetchone()
    return None if row is None else _row_to_video(row)


def list_videos(connection: psycopg.Connection[dict[str, Any]]) -> list[Video]:
    rows = connection.execute(
        f"SELECT {_VIDEO_COLUMNS} FROM videos ORDER BY upload_time DESC"
    ).fetchall()
    return [_row_to_video(row) for row in rows]


def create_video(
    connection: psycopg.Connection[dict[str, Any]],
    *,
    original_filename: str,
    uploader_id: str,
    mime_type: str,
    stored_video: StoredVideo,
    metadata: VideoMetadata,
    title: str | None = None,
    content_hash: str | None = None,
    protocol_group: ProtocolGroup = "individual",
) -> Video:
    video_id = str(uuid4())
    upload_time = datetime.now(timezone.utc)
    with connection:
        row = connection.execute(
            f"""
            INSERT INTO videos (
                id, title, original_filename, stored_filename, storage_path,
                uploader_id, upload_time, file_size_bytes, mime_type,
                duration_seconds, width, height, fps, codec, processing_status,
                metadata_extracted, content_hash, updated_at, protocol_group
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s,
                    'QUEUED', TRUE, %s, %s, %s)
            RETURNING {_VIDEO_COLUMNS}
            """,
            (
                video_id,
                title or original_filename,
                original_filename,
                stored_video.filename,
                str(stored_video.path),
                uploader_id,
                upload_time,
                stored_video.size_bytes,
                mime_type,
                metadata.duration_seconds,
                metadata.width,
                metadata.height,
                metadata.fps,
                metadata.codec,
                content_hash,
                upload_time,
                protocol_group,
            ),
        ).fetchone()

    if row is None:  # an INSERT ... RETURNING should always give the row back
        raise RuntimeError("Video insert returned no row")
    return _row_to_video(row)

class VideoProcessingBusy(Exception):
    """A running task still needs the source or its output directory."""


def delete_video(
    connection: psycopg.Connection[dict[str, Any]], video_id: str
) -> Video | None:
    """Delete the row and return it (so the caller can remove its files).

    Returns None when no video with this id exists.
    """
    with connection:
        # A queued ML job can be cancelled by the cascade. Lock the job before
        # checking its status so a worker cannot claim it during deletion.
        video = connection.execute(
            "SELECT processing_status FROM videos WHERE id = %s FOR UPDATE", (video_id,)
        ).fetchone()
        if video is None:
            return None
        if video["processing_status"] == "RUNNING":
            raise VideoProcessingBusy
        active = connection.execute("""
            SELECT job_type, status FROM processing_jobs
            WHERE video_id = %s AND status IN ('QUEUED', 'RUNNING') FOR UPDATE
        """, (video_id,))
        if any(job["job_type"] != "multimodal" or job["status"] == "RUNNING" for job in active):
            raise VideoProcessingBusy
        row = connection.execute(
            f"DELETE FROM videos WHERE id = %s RETURNING {_VIDEO_COLUMNS}",
            (video_id,),
        ).fetchone()
    return None if row is None else _row_to_video(row)


def start_video_processing(
    connection: psycopg.Connection, video_id: str
) -> bool:
    with connection:
        result = connection.execute(
            """
            UPDATE videos
            SET processing_status = 'RUNNING', updated_at = %s
            WHERE id = %s AND processing_status = 'QUEUED'
            """,
            (datetime.now(timezone.utc), video_id),
        )
    return result.rowcount == 1


def save_timeline_info(
    connection: psycopg.Connection,
    video_id: str,
    *,
    timeline_path: str,
    frame_count: int,
    is_vfr: bool,
) -> None:
    with connection:
        connection.execute(
            """
            UPDATE videos
            SET timeline_path = %s, frame_count = %s, is_vfr = %s, updated_at = %s
            WHERE id = %s
            """,
            (timeline_path, frame_count, is_vfr, datetime.now(timezone.utc), video_id),
        )


def fail_video_processing(connection: psycopg.Connection, video_id: str, error: str = "Processing failed") -> None:
    with connection:
        connection.execute(
            """
            UPDATE videos
            SET processing_status = 'FAILED', processing_error = %s, updated_at = %s
            WHERE id = %s
            """,
            (error, datetime.now(timezone.utc), video_id),
        )


def complete_video_processing(connection: psycopg.Connection, video_id: str) -> None:
    """Make playback available and hand the prepared video to ML atomically."""
    with connection:
        prepared = connection.execute(
            """
            UPDATE videos
            SET processing_status = 'COMPLETED', updated_at = %s
            WHERE id = %s AND processing_status = 'RUNNING'
            """,
            (datetime.now(timezone.utc), video_id),
        )
        if prepared.rowcount == 1:
            enqueue_analysis(connection, video_id)
