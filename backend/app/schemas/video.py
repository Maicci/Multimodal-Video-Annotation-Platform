"""Video upload API schemas."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel
from app.db.models.video import ProtocolGroup


class VideoProtocol(BaseModel):
    protocol_group: ProtocolGroup


class VideoUploadResponse(BaseModel):
    id: UUID
    filename: str
    status: str
    duration: float | None


class AnalysisStage(BaseModel):
    status: Literal["completed", "failed", "skipped", "unavailable"]
    reason: str | None
    reused: bool


class VideoListItem(BaseModel):
    id: UUID
    title: str
    filename: str
    protocol_group: ProtocolGroup
    size_bytes: int
    status: str
    uploaded_at: str
    duration: float | None = None

    processing_error: str | None = None
    analysis_status: str | None = None
    analysis_error: str | None = None
    analysis_job_id: UUID | None = None
    analysis_stages: dict[str, AnalysisStage] | None = None
    transcription_status: str | None = None
    transcription_error: str | None = None
    transcription_job_id: UUID | None = None
