# Multimodal processing

## Main app

```mermaid
flowchart LR
    Upload[Administrator uploads video] --> Prepare[API prepares media]
    Prepare -->|One transaction| Ready[Video ready and ML job queued]
    Ready --> Player[Player and annotation tools]
    Ready --> Worker[CPU analysis worker]
    Worker --> Transcript[Admin status and transcript]
    Worker --> Results[Per-video artifacts for JSON export]
```

The normal Compose stack runs one CPU analysis worker alongside the API, frontend and PostgreSQL. Upload an MP4 or MOV in the administrator's video list. The API prepares the display-frame timeline, thumbnails and playback waveform. When these succeed, one transaction marks the video ready and queues a `multimodal` job. Playback and annotation can begin at that point. A rejected upload or failed media preparation creates no analysis job.

The worker claims the oldest queued video, reads its stored timeline and runs MediaPipe pose and face tracking, gesture rules, openSMILE audio features, a waveform extractor and faster-whisper. Point events identify displayed frames. Interval end frames are exclusive, so an interval can end at the frame count. A video without audio still has visual analysis and records the audio stages as skipped.

The administrator can see analysis progress, open a completed transcript and retry failed analysis. An older prepared upload can be queued using **Run analysis**. The API keeps earlier jobs and usable transcripts, including a transcript that succeeded when another stage failed. Human annotations and summaries stay independent. The administrator's JSON export includes automatic results in `automatic_outputs`. Annotation CSV contains human-authored rows. See the [API guide](api/README.md) for job and export endpoints.

**Retry analysis** creates a new attempt. After a partial failure, it reads the previous attempt's saved results, reruns the failed or unavailable stages, and reuses the successful outputs and waveform. For example, retrying facial analysis preserves the original acoustic measurements and transcript. If pose failed, the worker also retries gesture detection that depended on it. Each attempt has its own files. If a retry fails before publishing, the previous results remain available for export and the next retry.

### Storage and recovery

PostgreSQL stores job status, timing, stage outcomes and the transcript. The shared video volume stores the full result in `analysis/<video-id>/<job-id>/processing.json` and the extracted `waveform.json` when audio is available. The worker publishes files before committing the terminal job state. Deleting a video also removes its job records and analysis directory. Queued automatic analysis can be cancelled by deleting the video. A running job must finish before deletion.

One worker owns the queue through a PostgreSQL session lock. After the worker stops, its successor requeues interrupted runs and recovers them using the same job ID. Restarting the API preserves pending analysis. Each attempt has a one-hour deadline by default, configurable through the worker's `ML_JOB_TIMEOUT_SECONDS` environment variable. Review failed or skipped stages in the JSON export. The first worker build downloads the versioned MediaPipe models with SHA-256 checksums. The first audio analysis downloads the configured Whisper model (`tiny` by default) into the shared model-cache volume.

Set `WHISPER_MODEL` before starting Compose to choose a different faster-whisper model. The API records the selection when it queues each job. Restarts and retries of a partial result use the originally selected model. On upgrade, start the API before the worker so startup can add the nullable `processing_jobs.retry_of_job_id` column. Existing jobs and artifacts need no backfill.

## Standalone example

The separate service in `examples/` also uses the extractor. The following commands and in-memory queue description apply to that example.

Install the optional backend set with `python -m pip install -r requirements-ml.txt`. Install FFmpeg and FFprobe separately. Download the [MediaPipe Pose Landmarker Lite task model](https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task) to `models/pose_landmarker_lite.task`, or set `MEDIAPIPE_POSE_MODEL` to its path. Faster-whisper uses `tiny.en` on CPU with int8 by default; set `WHISPER_MODEL` to choose another model. The first Whisper run downloads its model.

Create a video using `POST /api/videos`, upload the media as multipart field `file` to `POST /api/videos/{video_id}/upload`, then start work with `POST /api/videos/{video_id}/processing`. The response contains a job ID; poll `GET /api/processing/jobs/{job_id}` for `Queued`, `Running`, `Completed`, or `Failed`. The request only queues work: waveform generation and the lazily loaded faster-whisper model run in the background worker. Tool failures are included in the job's `error` field and processing metadata. Uploads are limited to 1 GiB and `.mp4`, `.mov`, `.mkv`, or `.webm` extensions.

Per-video artifacts are written beside the uploaded source under `artifacts/`. `waveform.json` contains 100 ms min/max/RMS amplitude buckets; `processing.json` retains the normalized automatic outputs, tool timings, timestamps, artifact references, and any processor errors for backend/export use. Annotation-facing segment and summary data remains user-authored; automatic pose, audio-feature, transcript, and waveform data is not rendered in the annotator interface.

The queue and job state live only in this server process. Restarting the server loses job status; this is deliberately a minimal prototype, not a durable queue or a multi-worker deployment.

## OpenPose feasibility and backend decision

OpenPose supports CPU-only and GPU-backed build configurations, but a successful build and inference test have not been completed for this prototype. Its buildability is therefore unverified, not disproven. Keep MediaPipe Pose Landmarker Lite as the prototype backend because it is integrated and has a successful sample-video run recorded below. Revisit OpenPose if its output quality or compatibility becomes a requirement, and verify it with a build and sample inference before switching.

## Normalized output

All timestamps are seconds from the media start. Each tool has `provider`, `status`, and `duration_seconds`; tool errors are isolated so another tool can still return results.

- `pose`: `coordinate_space: normalized_image`; `frames` contain `timestamp_seconds` and `landmarks`. Each landmark has its model index and normalized `x`, `y`, `z`, and `visibility` values. Frames are sampled at up to 2 Hz.
- `facial_expressions`: MediaPipe Face Landmarker emits timestamped blendshape category and score values at up to 2 Hz when `models/face_landmarker.task` or `MEDIAPIPE_FACE_MODEL` is available.
- `audio_features`: new analyses summarize openSMILE eGeMAPSv02 low-level
  descriptors in approximately one-second windows. Each window carries its
  start/end seconds, a feature-name-to-number `values` object, and the displayed
  frame range when a frame map is available. The final window follows the
  decoded sample count. A tail shorter than 100 ms joins the preceding window.
  Audio shorter than 100 ms is reported as skipped. Previously stored
  `feature_level: functionals` artifacts retain their 88 whole-clip features.
  Use the feature level when comparing results across runs. See the
  [interval retrieval rule](architecture/temporal-alignment.md).
- `transcripts`: model, language, language probability, and `segments`; each segment has `start_seconds`, `end_seconds`, and `text`.
- `source_metadata`: filename, duration, dimensions, frame rate, video codec, and optional audio codec/sample rate.
- `waveform`: sample rate, sample count, 100 ms amplitude buckets, and the persisted waveform artifact path.
- `processing`: canonical job status, start/end timestamps, end-to-end and tool durations, artifact references, errors, and process peak resident memory where Linux `/proc` is available.

## Sample measurement

Measured in a single run with a 10-second, 640 x 426, 10-fps H.264/AAC fixture (MediaPipe's sample person image repeated as video, with the short JFK speech clip). Hardware and software environment details were not recorded; timings and memory use will vary by environment. The benchmark model files were already downloaded; model download time is excluded. The tool durations include backend initialization and inference; the pipeline duration also includes FFmpeg audio extraction.

| Stage | Result | Wall time |
| --- | --- | ---: |
| MediaPipe Pose Lite | 20 frames sampled; 20 detections, 33 landmarks each | 1.44 s |
| openSMILE eGeMAPSv02 | 88 functionals | 0.84 s |
| faster-whisper tiny.en, CPU int8 | 2 timestamped transcript segments | 1.43 s |
| Full pipeline | all three stages plus audio extraction | 3.84 s |

Observed process peak RSS was about 650 MiB in this run. Treat this as a rough reference, not a minimum resource requirement; allow additional memory for model cache and input storage. Larger Whisper models, higher pose sampling rates, and concurrent workers increase resource use. This is a single synthetic 10-second sample, not a throughput guarantee. The speech was recognized as “And so my fellow Americans ask not what your country can do for you / ask what you can do for your”.

## Cross-modality timeline validation

All modality timestamps and intervals use seconds from media start. Processing metadata rejects pose or face frame timestamps, transcript/audio intervals, gesture events, and waveform intervals that fall outside the video duration or have reversed/non-positive ranges. Tool-specific precision remains limited by frame sampling, codec playback behavior, and reported media timestamps.

For reproducibility, record the operating system, CPU/GPU model, Python package versions, FFmpeg version, MediaPipe task model, Whisper model, openSMILE feature set, pose/face sampling interval, and total processing duration alongside each benchmark run. The existing sample measurement is illustrative rather than a throughput guarantee.

## Reproduction fixture

The benchmark used the [MediaPipe pose image](https://storage.googleapis.com/mediapipe-assets/pose.jpg) and [Whisper JFK audio fixture](https://raw.githubusercontent.com/openai/whisper/main/tests/jfk.flac); neither is checked into this repository. The pipeline decodes audio to mono 16 kHz PCM with FFmpeg and passes the signal directly to openSMILE, so the `soxi`/`mediainfo` programs are not needed. `av<19` is pinned because PyAV 19 failed the faster-whisper decode call during validation.
