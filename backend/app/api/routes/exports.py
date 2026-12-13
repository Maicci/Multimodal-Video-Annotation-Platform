"""Administrator/reviewer research export endpoints."""

from __future__ import annotations

import logging
import tempfile
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import JSONResponse, PlainTextResponse, StreamingResponse
from starlette.background import BackgroundTask

from app.api.dependencies import Connection, CurrentUser
from app.repositories.export_repository import (
    ExportFilters, ExportRevision, agreement_rows, annotation_export_rows,
    export_options, export_processing_rows, export_videos,
)
from app.services.agreement_report import video_agreement_reports
from app.services.agreement_summary import summarize_pairs
from app.services.export_service import build_csv, build_json_export, write_json_export
from app.services.video_storage import analysis_directory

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
SelectedFilters = Annotated[ExportFilters, Depends(ExportFilters)]


@router.get("/api/exports/csv")
def export_csv(connection: Connection, revision: SelectedRevision, filters: SelectedFilters):
    rows = annotation_export_rows(connection, revision, filters)
    return PlainTextResponse(build_csv(rows), media_type="text/csv", headers={
        "Content-Disposition": "attachment; filename=annotations.csv",
    })


@router.get("/api/exports/json")
def export_json(connection: Connection, revision: SelectedRevision, filters: SelectedFilters):
    humans = annotation_export_rows(connection, revision, filters)
    eligible = list({row["video_id"] for row in humans}) if filters.requires_contributor else None
    videos = export_videos(connection, filters, eligible)
    processing = export_processing_rows(connection, [video["id"] for video in videos])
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


@router.get("/api/exports/options")
def filter_options(connection: Connection, user: CurrentUser):
    require_export_role(user)
    return export_options(connection, submitted_only=user["role"] == "reviewer")


@router.get("/api/exports/agreement")
def shared_agreement_report(connection: Connection, user: CurrentUser, filters: SelectedFilters):
    require_export_role(user)
    videos = video_agreement_reports(agreement_rows(connection, filters))
    return {
        "revision": "submitted",
        "protocol_group": "shared",
        "videos": videos,
        "pair_summaries": summarize_pairs(videos),
    }


@router.get("/api/exports/agreement/{video_id}")
def agreement_report(video_id: UUID, connection: Connection, user: CurrentUser):
    require_export_role(user)
    reports = video_agreement_reports(agreement_rows(connection, ExportFilters(video_id=video_id), shared_only=False))
    if not reports:
        raise HTTPException(404, "Video not found")
    return reports[0]
