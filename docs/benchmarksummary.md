# Member 4 Processing Benchmark Summary

**Date:** 2026-11-25
**Status:** Executed local benchmark; model-weight prerequisites are incomplete.

## Environment

- Operating system: Linux 7.2.15-76070215-generic, x86_64
- Python: 3.13.15
- CPU: 12 logical processors
- Host memory: 16 GB
- FFmpeg: 7.1.3
- MediaPipe: 1.1.0
- faster-whisper: 1.2.1
- openSMILE: 2.6.0
- NumPy: 2.5.4
- PyAV: 18.1.0
- Whisper model: `tiny.en`, CPU, int8
- Pose model: not installed
- Face Landmarker model: not installed

## Dataset

A local 8-second synthetic dataset was generated under `processing/tests/fixtures/benchmark/`:

- `cfr.mp4`: 25 fps H.264/AAC CFR clip
- `vfr.mp4`: 10 fps for 4 seconds, 30 fps afterward, H.264/AAC VFR clip
- `silent.mp4`: 25 fps H.264 video with no audio
- `mov.mov`: MP4 codec stream in a `.mov` container
- `corrupt.mp4`: invalid control fixture

## Observed results

| Fixture | Pipeline | Wall time | Peak RSS | openSMILE | Whisper | Pose | Face |
|---|---:|---:|---:|---|---|---|---|
| cfr.mp4 | Completed | 2.106 s | 338.4 MB | 1.059 s | 0.892 s | unavailable | unavailable |
| vfr.mp4 | Completed | 0.810 s | 381.3 MB | 0.178 s | 0.477 s | unavailable | unavailable |
| silent.mp4 | Completed | 0.085 s | 376.6 MB | skipped | skipped | unavailable | unavailable |
| mov.mov | Completed | 0.878 s | 376.6 MB | 0.189 s | 0.514 s | unavailable | unavailable |
| corrupt.mp4 | Failed | 0.036 s | 338.4 MB | not reached | not reached | not reached | not reached |

The benchmark measured 5 fixtures:

- Valid media fixtures: 4/4 attempted
- Pipeline success: 4/5 overall (80%)
- Pipeline success among valid fixtures: 4/4 (100%)
- Audio-stage success: 3/3 audio-bearing valid fixtures
- Silent/no-audio handling: detected correctly
- Corrupt-media rejection: detected correctly
- Pose success: 0/4 valid fixtures because the documented task model was absent
- Face success: 0/4 valid fixtures because the face task model was absent

A 50 ms end-timestamp tolerance is now used to accommodate codec/container duration rounding. This prevented the earlier false audio-window-alignment failures.

## Stage limitations

- Pose extraction is unavailable until `models/pose_landmarker_lite.task` is downloaded or `MEDIAPIPE_POSE_MODEL` is configured.
- Facial blendshape extraction is unavailable until a MediaPipe face task model is downloaded or `MEDIAPIPE_FACE_MODEL` is configured.
- openSMILE used a whole-clip functional window and is not a time-resolved feature stream.
- faster-whisper ran on CPU and returned no speech-required content for the synthetic tone fixtures.
- Synthetic sine/test-pattern content is not representative of speech, face visibility, gestures, or natural motion.
- Whisper model download/cache time was excluded from stage timing.
- Peak RSS values are coarse process observations and not a throughput or minimum-memory guarantee.
- Pipeline wall times include FFmpeg audio extraction and stage initialization.

## Known model limitations

- Pose Landmarker Lite quality decreases for occlusion, unusual viewpoints, small subjects, and motion blur.
- Face blendshape scores describe blendshape activation, not a definitive emotion label or clinical diagnosis.
- Gesture events are rule-based vertical movement signals and can produce false positives.
- Whisper transcript quality depends on language, noise, accent, reverberation, model size, and audio duration.
- openSMILE functionals summarize the full audio window and should not be interpreted as instant acoustic values.

## Reproduction

```sh
for fixture in processing/tests/fixtures/benchmark/*.mp4 processing/tests/fixtures/benchmark/*.mov; do
  PYTHONPATH=. .venv/bin/python /tmp/member4_benchmark.py "$fixture"
done
```

Install the optional ML dependencies and pose/face task models before production benchmarking. Repeat each fixture several times and record package versions, host hardware, model checksums, cold/warm cache state, and concurrent-worker count for stable research statistics.
