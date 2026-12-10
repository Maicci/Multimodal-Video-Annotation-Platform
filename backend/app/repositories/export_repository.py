"""Read current annotations or the latest submitted revision for research exports."""

from typing import Any, Literal
from uuid import UUID

import psycopg

ExportRevision = Literal["current", "submitted"]

# Both exports and agreement use the latest immutable submission for assignment a.
_LATEST_SUBMISSION = """
    SELECT version, snapshot
    FROM annotation_review_events
    WHERE assignment_id = a.id AND snapshot IS NOT NULL
    ORDER BY version DESC LIMIT 1
"""


def annotation_export_rows(
    connection: psycopg.Connection[dict[str, Any]], revision: ExportRevision,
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
            ORDER BY a.video_id, a.user_id, segment.start_time, segment.id
        """).fetchall()

    return connection.execute("""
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
        ORDER BY w.video_id, w.author_id, w.start_time, w.segment_id
    """).fetchall()


def agreement_rows(
    connection: psycopg.Connection[dict[str, Any]], video_id: UUID | None = None,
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
        ) contributor ON true
        WHERE (%(video_id)s::uuid IS NULL AND v.protocol_group = 'shared')
           OR v.id = %(video_id)s::uuid
        ORDER BY v.original_filename, v.id, contributor.annotation_round, contributor.annotator_id
    """, {"video_id": video_id}).fetchall()
