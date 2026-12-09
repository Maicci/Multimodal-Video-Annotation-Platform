"""Verify that ML audio and the player use the same end of the video."""

import json
import shutil
import subprocess
import wave

import pytest

from backend.app.services.frame_timing import FrameTimeline
from processing.multimodal_processing import MultimodalProcessingPipeline


def test_audio_track_longer_than_displayed_video_stops_at_last_frame(tmp_path):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("This test requires FFmpeg and ffprobe")
    source = tmp_path / "long-audio.mp4"
    subprocess.run([
        "ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=blue:s=160x90:r=10:d=1",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
        "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True, timeout=20)
    probe = subprocess.run([
        "ffprobe", "-v", "error", "-show_entries", "stream=codec_type,duration",
        "-of", "json", str(source),
    ], check=True, capture_output=True, timeout=10)
    durations = {s["codec_type"]: float(s["duration"]) for s in json.loads(probe.stdout)["streams"]}
    assert durations["audio"] > durations["video"] + 1

    timeline = FrameTimeline.from_video(source)
    output = tmp_path / "analysis.wav"
    MultimodalProcessingPipeline("test", source, timeline=timeline)._extract_audio(output)
    with wave.open(str(output), "rb") as wav:
        assert wav.getnframes() / wav.getframerate() == pytest.approx(timeline.end_time, abs=1 / 16000)
