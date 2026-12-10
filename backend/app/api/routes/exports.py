"""Administrator/reviewer research export endpoints."""

from __future__ import annotations

import logging
import tempfile
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from starlette.background import BackgroundTask

from app.api.dependencies import Connection, CurrentUser, get_current_user
from app.repositories.export_repository import ExportRevision, annotation_export_rows
from app.services.export_service import build_csv, build_json_export, write_json_export
from app.services.video_storage import analysis_directory
from app.services.agreement_service import raw_percentage, cohens_kappa, temporal_overlap

router = APIRouter(tags=["exports"])
logger = logging.getLogger(__name__)


def require_export_role(user: dict) -> dict:
    if user["role"] not in ("reviewer", "administrator"):
        raise HTTPException(403, "Reviewer or administrator role required")
    return user


def select_export_revision(user: CurrentUser, revision: ExportRevision | None = None) -> ExportRevision:
    require_export_role(user)
    if user["role"] == "reviewer":
        if revision == "current":
            raise HTTPException(403, "Current annotations require an administrator")
        return "submitted"
    return revision or "current"


SelectedRevision = Annotated[ExportRevision, Depends(select_export_revision)]


@router.get("/api/exports/csv")
def export_csv(connection: Connection, revision: SelectedRevision):
    rows = annotation_export_rows(connection, revision)
    return PlainTextResponse(build_csv(rows), media_type="text/csv", headers={
        "Content-Disposition": "attachment; filename=annotations.csv",
    })


@router.get("/api/exports/json")
def export_json(connection: Connection, revision: SelectedRevision):
    videos = connection.execute("""
        SELECT id, original_filename AS source_filename, duration_seconds,
               frame_count, is_vfr, protocol_group
        FROM videos ORDER BY upload_time
    """).fetchall()
    humans = annotation_export_rows(connection, revision)
    processing = connection.execute("""
        SELECT DISTINCT ON (j.video_id, j.job_type) j.id, j.video_id, j.job_type, j.result, v.storage_path
        FROM processing_jobs j JOIN videos v ON v.id = j.video_id
        WHERE j.result IS NOT NULL AND (
            j.status = 'COMPLETED' OR (j.job_type = 'multimodal' AND j.status = 'FAILED')
        )
        ORDER BY j.video_id, j.job_type, j.created_at DESC, j.id DESC
    """).fetchall()
    payload = build_json_export(videos, humans, processing)
    payload["revision"] = revision
    headers = {"Content-Disposition": "attachment; filename=annotations.json"}
    analysis_files = {
        str(row["video_id"]): analysis_directory(row["storage_path"], row["video_id"], row["id"]) / "processing.json"
        for row in processing if row["job_type"] == "multimodal"
    }
    if not analysis_files:
        return JSONResponse(payload, headers=headers)

    # Finish assembling the export before sending headers so missing artifacts produce
    # an explicit error and concurrent video deletion cannot truncate a successful response.
    output = tempfile.TemporaryFile()
    try:
        write_json_export(output, payload, analysis_files)
        output.seek(0)
    except OSError as error:
        output.close()
        logger.exception("Could not assemble automatic analysis export")
        raise HTTPException(503, "Unable to read or assemble the stored analysis export") from error
    except BaseException:
        output.close()
        raise
    return StreamingResponse(iter(lambda: output.read(256 * 1024), b""), media_type="application/json",
                             headers=headers, background=BackgroundTask(output.close))


@router.get("/api/exports/agreement/{video_id}")
def agreement_report(video_id: UUID, connection: Connection, user=Depends(get_current_user)):
    require_export_role(user)
    segments = connection.execute("""
        SELECT s.author_id, s.id, s.start_time, s.end_time, s.description
        FROM segments s
        WHERE s.video_id = %s
        ORDER BY s.author_id, s.start_time
    """, (str(video_id),)).fetchall()
    by_author: dict[str, list[dict]] = {}
    for segment in segments:
        by_author.setdefault(str(segment["author_id"]), []).append(segment)

    authors = list(by_author)
    comparisons = []
    for index, left_id in enumerate(authors):
        for right_id in authors[index + 1:]:
            left = by_author[left_id]
            right = by_author[right_id]
            overlaps = []
            paired_a = []
            paired_b = []
            for left_segment in left:
                best = max((temporal_overlap(left_segment, right_segment) for right_segment in right), default=0.0)
                overlaps.append(best)
            for right_segment in right:
                paired_a.append(right_segment["description"])
                paired_b.append(right_segment["description"])
            comparisons.append({
                "annotator_a": left_id,
                "annotator_b": right_id,
                "segment_count_a": len(left),
                "segment_count_b": len(right),
                "mean_temporal_overlap": round(sum(overlaps) / len(overlaps), 6) if overlaps else 0.0,
            })

    return {"video_id": str(video_id), "comparisons": comparisons}
