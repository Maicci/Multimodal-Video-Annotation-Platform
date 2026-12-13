"""Read current annotations or the latest submitted revision for research exports."""

from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID

import psycopg
from app.schemas.assignment import AnnotationStatus

ExportRevision = Literal["current", "submitted"]


@dataclass(frozen=True)
class ExportFilters:
    video_id: UUID | None = None
    annotator_id: UUID | None = None
    protocol_group: Literal["shared", "individual"] | None = None
    status: AnnotationStatus | None = None

    @property
    def requires_contributor(self) -> bool:
        return self.annotator_id is not None or self.status is not None


_VIDEO_FILTER = """
    (%(video_id)s::uuid IS NULL OR v.id = %(video_id)s::uuid)
    AND (%(protocol_group)s::text IS NULL OR v.protocol_group = %(protocol_group)s::text)
"""
_CONTRIBUTOR_FILTER = """
    (%(annotator_id)s::uuid IS NULL OR u.id = %(annotator_id)s::uuid)
    AND (%(status)s::text IS NULL OR a.status = %(status)s::text)
"""

# Both exports and agreement use the latest immutable submission for assignment a.
_LATEST_SUBMISSION = """
    SELECT version, snapshot
    FROM annotation_review_events
    WHERE assignment_id = a.id AND snapshot IS NOT NULL
    ORDER BY version DESC LIMIT 1
"""


def annotation_export_rows(
    connection: psycopg.Connection[dict[str, Any]], revision: ExportRevision, filters: ExportFilters,
) -> list[dict[str, Any]]:
    if revision == "submitted":
        return connection.execute(f"""
            SELECT a.video_id, v.original_filename AS source_filename, v.protocol_group,
                   a.user_id AS annotator_id, u.full_name AS annotator_name,
                   a.status, a.annotation_round, submission.version AS submission_version,
                   segment.id AS segment_id, segment.title AS segment_title,
                   segment.start_frame, segment.end_frame, segment.start_time, segment.end_time,
                   segment.description, segment.audio_description,
                   submission.snapshot ->> 'summary' AS summary,
                   (submission.snapshot ->> 'summary_version')::integer AS summary_version
            FROM video_assignments a
            JOIN videos v ON v.id = a.video_id
            JOIN users u ON u.id = a.user_id
            JOIN LATERAL ({_LATEST_SUBMISSION}) submission ON true
            LEFT JOIN LATERAL jsonb_to_recordset(submission.snapshot -> 'segments') AS segment(
                id uuid, title text, start_frame integer, end_frame integer,
                start_time double precision, end_time double precision,
                description text, audio_description text
            ) ON true
            WHERE {_VIDEO_FILTER} AND {_CONTRIBUTOR_FILTER}
            ORDER BY a.video_id, a.user_id, segment.start_time, segment.id
        """, vars(filters)).fetchall()

    return connection.execute(f"""
        WITH current_annotations AS (
            SELECT video_id, author_id, s.id AS segment_id, s.title AS segment_title,
                   s.start_frame, s.end_frame, s.start_time, s.end_time,
                   s.description, s.audio_description, vs.summary, vs.version AS summary_version
            FROM segments s FULL JOIN video_summaries vs USING (video_id, author_id)
        )
        SELECT w.video_id, v.original_filename AS source_filename, v.protocol_group,
               w.author_id AS annotator_id, u.full_name AS annotator_name,
               a.status, COALESCE(a.annotation_round, 1) AS annotation_round,
               NULL::integer AS submission_version,
               w.segment_id, w.segment_title, w.start_frame, w.end_frame, w.start_time, w.end_time,
               w.description, w.audio_description, w.summary, w.summary_version
        FROM current_annotations w
        JOIN videos v ON v.id = w.video_id
        JOIN users u ON u.id = w.author_id
        LEFT JOIN video_assignments a ON a.video_id = w.video_id AND a.user_id = w.author_id
        WHERE {_VIDEO_FILTER} AND {_CONTRIBUTOR_FILTER}
        ORDER BY w.video_id, w.author_id, w.start_time, w.segment_id
    """, vars(filters)).fetchall()


def export_videos(
    connection: psycopg.Connection[dict[str, Any]], filters: ExportFilters,
    matching_contributor_videos: list[UUID] | None,
) -> list[dict[str, Any]]:
    return connection.execute(f"""
        SELECT v.id, v.original_filename AS source_filename, v.duration_seconds,
               v.frame_count, v.is_vfr, v.protocol_group
        FROM videos v
        WHERE {_VIDEO_FILTER}
          AND (%(eligible)s::uuid[] IS NULL OR v.id = ANY(%(eligible)s::uuid[]))
        ORDER BY v.upload_time, v.id
    """, {**vars(filters), "eligible": matching_contributor_videos}).fetchall()


def export_processing_rows(
    connection: psycopg.Connection[dict[str, Any]], video_ids: list[UUID],
) -> list[dict[str, Any]]:
    return connection.execute("""
        SELECT DISTINCT ON (j.video_id, j.job_type) j.id, j.video_id, j.job_type, j.result, v.storage_path
        FROM processing_jobs j JOIN videos v ON v.id = j.video_id
        WHERE j.video_id = ANY(%s::uuid[]) AND j.result IS NOT NULL AND (
            j.status = 'COMPLETED' OR (j.job_type = 'multimodal' AND j.status = 'FAILED')
        )
        ORDER BY j.video_id, j.job_type, j.created_at DESC, j.id DESC
    """, (video_ids,)).fetchall()


def export_options(connection: psycopg.Connection[dict[str, Any]], *, submitted_only: bool) -> dict:
    videos = connection.execute("SELECT id, title AS name FROM videos ORDER BY name, id").fetchall()
    if submitted_only:
        annotators = connection.execute("""
            SELECT u.id, u.full_name AS name FROM users u
            WHERE EXISTS (
                SELECT 1 FROM video_assignments a JOIN annotation_review_events e ON e.assignment_id = a.id
                WHERE a.user_id = u.id AND e.snapshot IS NOT NULL
            )
            ORDER BY name, id
        """).fetchall()
    else:
        annotators = connection.execute("""
            SELECT u.id, u.full_name AS name FROM users u
            WHERE u.role = 'annotator'
               OR EXISTS (SELECT 1 FROM segments s WHERE s.author_id = u.id)
               OR EXISTS (SELECT 1 FROM video_summaries vs WHERE vs.author_id = u.id)
            ORDER BY name, id
        """).fetchall()
    return {"videos": videos, "annotators": annotators}


def agreement_rows(
    connection: psycopg.Connection[dict[str, Any]], filters: ExportFilters, *, shared_only: bool = True,
) -> list[dict[str, Any]]:
    """Include shared videos with no submissions, or just the requested video."""
    return connection.execute(f"""
        SELECT v.id AS video_id, v.original_filename AS source_filename, v.protocol_group,
               v.frame_count, contributor.*
        FROM videos v
        LEFT JOIN LATERAL (
            SELECT a.user_id AS annotator_id, u.full_name AS annotator_name,
                   a.annotation_round, a.status, submission.version AS submission_version,
                   submission.snapshot -> 'segments' AS segments
            FROM video_assignments a
            JOIN users u ON u.id = a.user_id
            JOIN LATERAL ({_LATEST_SUBMISSION}) submission ON true
            WHERE a.video_id = v.id AND v.protocol_group = 'shared'
              AND {_CONTRIBUTOR_FILTER}
        ) contributor ON true
        WHERE {_VIDEO_FILTER} AND (NOT %(shared_only)s OR v.protocol_group = 'shared')
          AND (NOT %(requires_contributor)s OR contributor.annotator_id IS NOT NULL)
        ORDER BY v.original_filename, v.id, contributor.annotation_round, contributor.annotator_id
    """, {**vars(filters), "shared_only": shared_only, "requires_contributor": filters.requires_contributor}).fetchall()
