"""Compatibility imports for the standalone example and existing callers."""

from processing.multimodal_processing import (
    MultimodalProcessingPipeline,
    ProcessingJobManager,
    ProcessingStatus,
    build_alignment_reference,
    validate_modality_timeline,
)

__all__ = [
    "MultimodalProcessingPipeline",
    "ProcessingJobManager",
    "ProcessingStatus",
    "build_alignment_reference",
    "validate_modality_timeline",
]
