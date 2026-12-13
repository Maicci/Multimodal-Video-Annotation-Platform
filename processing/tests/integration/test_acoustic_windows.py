"""Exercise real openSMILE measurements and frame alignment on generated VFR media."""
import json
import math
import os
import subprocess

import pytest

from backend.app.services.frame_timing import FrameTimeline
from processing.multimodal_processing import MultimodalProcessingPipeline


@pytest.mark.skipif(os.getenv("RUN_OPENSMILE_SMOKE") != "1", reason="Set RUN_OPENSMILE_SMOKE=1 to run real openSMILE")
def test_acoustic_windows_recover_two_distinct_intervals_and_the_video_tail(tmp_path, monkeypatch):
    source = tmp_path / "quiet-loud-vfr.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=s=128x72:r=20:d=3.4",
        "-f", "lavfi", "-i", "aevalsrc='if(lt(t,2),0.02,0.65)*sin(2*PI*220*t)':s=16000:d=3.4",
        "-vf", "select='if(lt(t,1),not(mod(n,2)),1)'", "-fps_mode", "vfr", "-c:v", "libx264",
        "-c:a", "aac", str(source),
    ], check=True, timeout=30)
    timeline = FrameTimeline.from_video(source)
    assert not timeline.is_constant_frame_rate()

    pipeline = MultimodalProcessingPipeline("acoustic-fixture", source, timeline=timeline)
    for stage in ("_run_pose", "_run_facial_expressions", "_run_whisper"):
        monkeypatch.setattr(pipeline, stage, lambda *_: {"status": "skipped", "reason": "Acoustic-only test"})
    pipeline.run()
    artifact = json.loads((pipeline.artifact_dir / "processing.json").read_text())
    features = artifact["audio_features"]
    assert features["status"] == "completed", features
    assert features["feature_set"] == "eGeMAPSv02"
    assert features["feature_level"] == "low_level_descriptors"
    assert features["aggregation"] == "mean"
    assert features["version"]
    windows = features["windows"]
    assert [window["start_seconds"] for window in windows] == pytest.approx([0, 1, 2, 3])
    assert [window["end_seconds"] for window in windows] == pytest.approx([1, 2, 3, 3.4])
    assert windows[-1]["end_seconds"] == pytest.approx(timeline.end_time, abs=1 / features["sample_rate_hz"])
    assert windows[-1]["end_frame"] == timeline.frame_count

    frame_edges = [*timeline.timestamps, timeline.end_time]
    for window in windows:
        values = window["values"]
        assert len(values) == 25
        assert all(math.isfinite(value) for value in values.values())
        # Derive the frame range independently from decoded presentation intervals.
        displayed = [frame for frame, (start, end) in enumerate(zip(frame_edges, frame_edges[1:]))
                     if start < window["end_seconds"] and end > window["start_seconds"]]
        assert displayed == list(range(window["start_frame"], window["end_frame"]))
    for previous, following in zip(windows, windows[1:]):
        assert previous["end_seconds"] == pytest.approx(following["start_seconds"], abs=1 / features["sample_rate_hz"])

    def select(start_frame, end_frame):
        start, end = frame_edges[start_frame], frame_edges[end_frame]
        by_time = [w for w in windows if w["start_seconds"] < end and w["end_seconds"] > start]
        by_frame = [w for w in windows if w["start_frame"] < end_frame and w["end_frame"] > start_frame]
        assert by_time and by_time == by_frame
        return by_time

    quiet = select(timeline.time_to_frame(0.3), timeline.time_to_frame(0.8))
    loud = select(timeline.time_to_frame(2.2), timeline.time_to_frame(2.7))
    assert max(w["values"]["Loudness_sma3"] for w in quiet) < min(
        w["values"]["Loudness_sma3"] for w in loud
    )
