"""Research-ready CSV and JSON export assembly."""

from __future__ import annotations

import csv
import io
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO, Iterable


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

    automatic: dict[str, dict] = {}
    for row in processing_rows:
        if row.get("result") is not None:
            automatic.setdefault(str(row["video_id"]), {})[row.get("job_type", "transcription")] = row["result"]
    result_videos = []
    for video in videos:
        video_id = str(video["id"])
        outputs = automatic.get(video_id)
        if outputs and len(outputs) == 1 and "multimodal" not in outputs:
            # Keep the original payload for exports containing only one legacy job type.
            outputs = next(iter(outputs.values()))
        result_videos.append({
            "id": video_id,
            "source_filename": video["source_filename"],
            "duration_seconds": video["duration_seconds"],
            "frame_count": video["frame_count"],
            "is_vfr": video["is_vfr"],
            "human_annotations": list(humans.get(video_id, {}).values()),
            "automatic_outputs": outputs,
        })

    return {
        "export_version": "1.0",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "videos": result_videos,
    }


def write_json_export(output: BinaryIO, payload: dict, analysis_files: dict[str, Path]) -> None:
    """Copy the worker's atomic JSON artifacts without loading dense frame data into memory."""
    def encode(value) -> bytes:
        return json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")

    metadata = {key: value for key, value in payload.items() if key != "videos"}
    # Leave each serialized object open to append its streamed field.
    output.write(encode(metadata)[:-1] + b',"videos":[')
    for index, video in enumerate(payload["videos"]):
        if index:
            output.write(b",")
        artifact = analysis_files.get(video["id"])
        if artifact is None:
            output.write(encode(video))
            continue
        fields = {key: value for key, value in video.items() if key != "automatic_outputs"}
        output.write(encode(fields)[:-1] + b',"automatic_outputs":{"multimodal":')
        with artifact.open("rb") as source:
            shutil.copyfileobj(source, output, length=256 * 1024)
        for kind, result in video["automatic_outputs"].items():
            if kind != "multimodal":
                output.write(b"," + encode(kind) + b":" + encode(result))
        output.write(b"}}")
    output.write(b"]}")
