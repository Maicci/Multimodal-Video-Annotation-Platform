"""Unit tests for Sprint 4 export and agreement primitives."""

from app.services.agreement_service import (
    cohens_kappa,
    raw_percentage,
    temporal_overlap,
)
from app.services.export_service import build_csv, build_json_export
from app.services.automatic_summary_service import (
    build_automatic_summaries,
    extractive_summary,
    llm_summary_disabled,
)


def test_csv_has_one_row_per_segment():
    csv_text = build_csv([{
        "video_id": "video-1",
        "source_filename": "clip.mp4",
        "annotator_id": "user-1",
        "annotator_name": "Annotator",
        "segment_id": "segment-1",
        "segment_title": "Opening",
        "protocol_group": "individual", "annotation_round": 1,
        "submission_version": None, "status": "in_progress",
        "start_frame": 0,
        "end_frame": 10,
        "start_time": 0.0,
        "end_time": 1.0,
        "description": "Visual description",
        "audio_description": "Audio description",
    }])

    assert csv_text.count("\n") == 2
    assert "clip.mp4" in csv_text
    assert "Visual description" in csv_text


def test_json_separates_human_and_automatic_outputs():
    payload = build_json_export(
        [{
            "id": "video-1",
            "source_filename": "clip.mp4",
            "duration_seconds": 2.0,
            "frame_count": 20,
            "protocol_group": "individual",
            "is_vfr": False,
        }],
        [{
            "video_id": "video-1",
            "annotator_id": "user-1",
            "annotator_name": "Annotator",
            "segment_id": "segment-1",
            "segment_title": "Opening",
            "annotation_round": 1, "submission_version": None, "status": "in_progress",
            "start_frame": 0,
            "end_frame": 10,
            "start_time": 0.0,
            "end_time": 1.0,
            "description": "Visual",
            "audio_description": "Audio",
            "summary": "Human summary",
            "summary_version": 1,
        }],
        [{"video_id": "video-1", "result": {"transcripts": {"segments": []}}}],
    )

    video = payload["videos"][0]
    assert video["human_annotations"]
    assert video["automatic_outputs"] == {"transcripts": {"segments": []}}
    assert payload["export_version"] == "1.1"


def test_agreement_metrics_are_reproducible():
    assert raw_percentage(["yes", "no", "yes"], ["yes", "no", "no"]) == 2 / 3
    assert cohens_kappa(["yes", "no"], ["yes", "no"]) == 1.0


def test_temporal_overlap_is_intersection_over_union():
    left = {"start_time": 0.0, "end_time": 2.0}
    right = {"start_time": 1.0, "end_time": 3.0}
    assert temporal_overlap(left, right) == 1 / 3


def test_extractive_summary_is_separate_from_human_text():
    result = extractive_summary([
        {"start_seconds": 3.0, "end_seconds": 4.0, "text": "Longer second sentence."},
        {"start_seconds": 0.0, "end_seconds": 1.0, "text": "Opening sentence."},
    ], max_sentences=2)

    assert result["method"] == "extractive"
    assert result["summary"] == "Opening sentence. Longer second sentence."


def test_automatic_summary_bundle_is_separate_and_configured():
    result = build_automatic_summaries([
        {"start_seconds": 0.0, "end_seconds": 1.0, "text": "Opening sentence."},
    ])

    assert result["type"] == "whole_video_automatic_summary"
    assert result["traditional"]["method"] == "extractive"
    assert result["llm"]["method"] == "abstractive"


def test_unconfigured_llm_summary_is_visible_failure():
    result = llm_summary_disabled("test provider unavailable")

    assert result["status"] == "failed"
    assert result["summary"] is None
    assert result["error"] == "test provider unavailable"
