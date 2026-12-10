"""Verify that ML audio and the player use the same end of the video."""

import json
import shutil
import subprocess
import wave

import numpy as np
import pytest

from backend.app.services.frame_timing import FrameTimeline
from backend.app.services.waveform import load_waveform, waveform_path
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


@pytest.mark.parametrize("offset", [2, 0, -0.6])
def test_vfr_audio_and_playback_waveform_use_displayed_pts(tmp_path, offset):
    if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
        pytest.skip("This test requires FFmpeg and ffprobe")
    source = tmp_path / "original" / "clock.mp4"
    source.parent.mkdir()
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error",
        "-f", "lavfi", "-i", "color=blue:s=160x90:r=20:d=2",
        "-f", "lavfi", "-i", "sine=frequency=440:duration=2:sample_rate=16000",
        "-vf", "select='if(lt(t,1),not(mod(n,2)),1)'", "-fps_mode", "vfr",
        "-output_ts_offset", str(offset), "-c:v", "libx264", "-c:a", "aac", str(source),
    ], check=True, timeout=20)
    timeline = FrameTimeline.from_video(source)
    assert not timeline.is_constant_frame_rate()
    assert timeline.start_time == pytest.approx(max(0, offset))

    output = tmp_path / "analysis.wav"
    MultimodalProcessingPipeline("clock", source, timeline=timeline)._extract_audio(output)
    with wave.open(str(output), "rb") as wav:
        samples = np.frombuffer(wav.readframes(wav.getnframes()), dtype="<i2")
        first_tone = np.flatnonzero(samples > 2000)[0] / wav.getframerate()
        assert first_tone == pytest.approx(timeline.start_time, abs=0.01)
        assert wav.getnframes() / wav.getframerate() == pytest.approx(timeline.end_time, abs=1 / wav.getframerate())

    # Earlier cached peaks used the rebased audio clock. Opening the video
    # upgrades them to the same source clock as the analysis.
    cached = waveform_path(source)
    cached.parent.mkdir()
    cached.write_text(json.dumps({"duration": 1, "status": "completed", "peaks": [0]}))
    waveform = load_waveform(source)
    peaks = np.array(waveform["peaks"])
    bin_duration = waveform["duration"] / len(peaks)
    assert np.flatnonzero(peaks > 0.05)[0] * bin_duration == pytest.approx(timeline.start_time, abs=bin_duration)
    assert json.loads(cached.read_text()) == waveform
