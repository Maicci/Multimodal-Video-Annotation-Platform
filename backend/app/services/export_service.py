"""Research-ready CSV and JSON export assembly."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone
from typing import Iterable
from uuid import UUID


def build_csv(segment_rows: Iterable[dict]) -> str:
    """Return one CSV row per human-authored segment."""
    fields = [
        "video_id", "source_filename", "annotator_id", "annotator_name",
        "segment_id", "segment_title", "start_frame", "end_frame",
        "start_time", "end_time", "video_description", "audio_description",
    ]
    output = io.StringIO(newline="")
    writer = csv.DictWriter(output, fieldnames=fields, extrasaction="ignore")
    writer.writeheader()
    for row in segment_rows:
        writer.writerow({
            "video_id": str(row["video_id"]),
            "source_filename": row["source_filename"],
            "annotator_id": str(row["annotator_id"]),
            "annotator_name": row["annotator_name"],
            "segment_id": str(row["segment_id"]),
            "segment_title": row["segment_title"],
            "start_frame": row["start_frame"],
            "end_frame": row["end_frame"],
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "video_description": row["description"],
            "audio_description": row["audio_description"],
        })
    return output.getvalue()


def build_json_export(
    videos: Iterable[dict],
    human_rows: Iterable[dict],
    processing_rows: Iterable[dict],
) -> dict:
    """Group human annotations by video and annotator; keep automatic output separate."""
    humans: dict[str, dict[str, dict]] = {}
    for row in human_rows:
        video_id = str(row["video_id"])
        annotator_id = str(row["annotator_id"])
        video = humans.setdefault(video_id, {})
        annotator = video.setdefault(annotator_id, {
            "annotator_id": annotator_id,
            "annotator_name": row["annotator_name"],
            "segments": [],
            "video_summaries": [],
        })
        annotator["segments"].append({
            "id": str(row["segment_id"]),
            "title": row["segment_title"],
            "start_frame": row["start_frame"],
            "end_frame": row["end_frame"],
            "start_time": row["start_time"],
            "end_time": row["end_time"],
            "video_description": row["description"],
            "audio_description": row["audio_description"],
        })
        if row["summary"]:
            annotator["video_summaries"].append({
                "summary": row["summary"],
                "version": row["summary_version"],
            })

    automatic = {
        str(row["video_id"]): row["result"]
        for row in processing_rows
        if row.get("result") is not None
    }
    result_videos = []
    for video in videos:
        video_id = str(video["id"])
        result_videos.append({
            "id": video_id,
            "source_filename": video["source_filename"],
            "duration_seconds": video["duration_seconds"],
            "frame_count": video["frame_count"],
            "is_vfr": video["is_vfr"],
            "human_annotations": list(humans.get(video_id, {}).values()),
            "automatic_outputs": automatic.get(video_id),
        })

    return {
        "export_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "videos": result_videos,
    }
