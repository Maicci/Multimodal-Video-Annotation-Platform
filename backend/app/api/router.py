"""Composition point for API route modules."""

from fastapi import APIRouter

from app.api.routes import (
    annotation_reviews,
    annotation_sessions,
    assignments,
    auth,
    exports,
    instructions,
    processing,
    segments,
    users,
    video_summaries,
    videos,
)

api_router = APIRouter()
api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(instructions.router)
api_router.include_router(videos.router)
api_router.include_router(segments.router)
api_router.include_router(video_summaries.router)
api_router.include_router(assignments.router)

api_router.include_router(annotation_sessions.router)
api_router.include_router(annotation_reviews.router)

api_router.include_router(processing.router)
api_router.include_router(exports.router)
