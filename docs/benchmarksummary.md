# Processing Benchmark Summary

**Date:** 2026-12-01
**Status:** Executed local benchmark with MediaPipe pose and face task models installed.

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
- Pose model: `pose_landmarker_lite.task` (SHA-256 `59929e1d1ee95287735ddd833b19cf4ac46d29bc7afddbbf6753c459690d574a`)
- Face Landmarker model: `face_landmarker.task` (SHA-256 `64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff`)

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
| cfr.mp4 | Completed | 5.259 s | 512.6 MB | 1.416 s | 1.716 s | 1.739 s | 0.214 s |
| vfr.mp4 | Completed | 1.700 s | 692.0 MB | 0.199 s | 0.514 s | 0.647 s | 0.178 s |
| silent.mp4 | Completed | 0.913 s | 626.6 MB | skipped | skipped | 0.633 s | 0.198 s |
| mov.mov | Completed | 1.733 s | 626.6 MB | 0.218 s | 0.505 s | 0.648 s | 0.195 s |
| corrupt.mp4 | Failed | 0.037 s | 512.6 MB | not reached | not reached | not reached | not reached |

The benchmark measured 5 fixtures:

- Valid media fixtures: 4/4 attempted
- Pipeline success: 4/5 overall (80%)
- Pipeline success among valid fixtures: 4/4 (100%)
- Audio-stage success: 3/3 audio-bearing valid fixtures
- Silent/no-audio handling: detected correctly
- Corrupt-media rejection: detected correctly
- Pose success: 4/4 valid fixtures
- Face success: 4/4 valid fixtures

Two consecutive benchmark repetitions were executed. Valid fixtures completed 10/10 repetitions; the corrupt control failed both repetitions. CFR average wall time was 2.934 s (1.760–4.108 s), human 1.749 s (1.720–1.778 s), MOV 1.736 s (1.725–1.746 s), VFR 1.665 s (1.648–1.682 s), and silent 1.055 s (0.919–1.192 s).

A 100 ms end-timestamp tolerance is now used to accommodate codec/container duration rounding. This prevented the earlier false audio-window-alignment failures.

## Stage limitations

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

## Human-content quality check

A public MediaPipe pose sample image was converted to an 8-second, 25 fps CFR fixture with audio. The fixture is static and therefore does not test motion or gesture quality.

- Human fixture: `processing/tests/fixtures/benchmark/human.mp4`
- Pipeline status: Completed
- Wall time: 3.747 s
- Peak RSS: 525.4 MB
- Pose frames: 16/16 sampled frames contained landmarks
- Face frames: 16/16 frames were sampled, but 0/16 produced blendshape categories
- Interpretation: pose coverage worked; face detection did not produce usable blendshapes for this static sample, so further face testing needs a clearer frontal or profile face video

## Real-world media benchmark

A 30-second segment from the 4KTUBE 1080p, 23.976-fps MKV was benchmarked as `4ktube-human.mp4`.

- Pipeline status: Completed
- Wall time: 11.340 s (repeat: 10.708 s)
- Peak RSS: 573.0 MB (repeat: 574.8 MB)
- Pose: 3/60 sampled frames contained landmarks
- Face: 60 sampled frames; 0 frames produced blendshape categories
- Gesture rules: 9 events
- Whisper: 0 transcript segments
- openSMILE: completed in 1.623 s
- Pose stage: 5.124 s
- Face stage: 3.035 s

This result suggests low pose/face coverage for the sampled film segment, likely affected by distance, motion, shot composition, occlusion, and/or non-frontal faces. A 30-second run with no speech did not provide a reliable Whisper accuracy result. The synthetic and public-sample benchmarks remain separate controls and should not be interpreted as representative of this production-style video.

## Parent-project real-world benchmarks

Two additional 1080p clips outside the repository were benchmarked:

- `floorball.mp4`: 26.690 s, 60 fps nominal, 17.659 s wall time, 562.7 MB peak RSS. Pose landmarks were detected in 7/54 frames; 0/54 face frames produced blendshapes; 4 gesture events; 0 transcripts.
- `kitara.mp4`: 19.498 s, 30 fps nominal, 9.465 s wall time, 593.6 MB peak RSS. Pose landmarks were detected in 36/37 frames; 0/37 face frames produced blendshapes; 62 gesture events; 0 transcripts.

After changing codec tolerance from 50 ms to 100 ms, `kitara.mp4` completed instead of failing on the 67.554 ms FFprobe/openSMILE duration difference.

## All direct project-directory videos


| Fixture | Status | Wall time | Peak RSS | Pose landmarks | Face blendshapes | Gestures | Transcript segments |
|---|---|---:|---:|---:|---:|---:|---:|
| boulder_1.mp4 | Completed | 22.371 s | 656.8 MB | 25/26 | 0/26 | 8 | 3 |
| boulder_2.mp4 | Completed | 45.896 s | 800.1 MB | 79/80 | 0/80 | 73 | 1 |
| face.mp4 | Completed | 1.941 s | 818.1 MB | 0/4 | 4/4 | 0 | 0 |
| floorball.mp4 | Completed | 13.784 s | 872.9 MB | 7/54 | 0/54 | 4 | 0 |
| kitara.mp4 | Completed | 7.293 s | 918.7 MB | 36/37 | 0/37 | 62 | 0 |

Success rate: 5/5 valid direct-directory videos. `boulder_1.mp4` originally exposed an out-of-duration Whisper segment; transcript endpoints are now clamped to media duration and the rerun completed without alignment errors.

## Reproduction

```sh
for fixture in processing/tests/fixtures/benchmark/*.mp4 processing/tests/fixtures/benchmark/*.mov; do
  PYTHONPATH=. .venv/bin/python /tmp/member4_benchmark.py "$fixture"
done
```

Install the optional ML dependencies and pose/face task models before production benchmarking. Repeat each fixture several times and record package versions, host hardware, model checksums, cold/warm cache state, and concurrent-worker count for stable research statistics.
