"""Run one CPU extraction in its own process and private staging directory."""

import argparse
import json
from pathlib import Path

from backend.app.services.frame_timing import FrameTimeline
from processing.multimodal_processing import MultimodalProcessingPipeline


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video_id")
    parser.add_argument("source", type=Path)
    parser.add_argument("timeline", type=Path)
    parser.add_argument("model")
    parser.add_argument("output", type=Path)
    parser.add_argument("--duration", type=float)
    parser.add_argument("--retry-from", type=Path, help="Reuse successful stages from this video's previous attempt.")
    args = parser.parse_args()
    timeline = FrameTimeline.load(args.timeline, duration=args.duration)
    result = MultimodalProcessingPipeline(
        args.video_id, args.source, artifact_dir=args.output, timeline=timeline,
        whisper_model=args.model,
    ).run(retry_from=args.retry_from)
    # The worker only needs these two sections. Large numeric arrays stay on disk.
    processing = result["processing"]
    # Keep the stage's own diagnostic alongside its status. The combined job
    # error can be truncated and does not include skips or unavailable models.
    processing["stage_reasons"] = {
        name: stage.get("error") or stage.get("reason")
        for name in processing["stage_summary"]
        if (stage := result[name]).get("error") or stage.get("reason")
    }
    compact = {"transcripts": result["transcripts"], "processing": processing}
    (args.output / "job.json").write_text(json.dumps(compact, allow_nan=False), encoding="utf-8")


if __name__ == "__main__":
    main()
