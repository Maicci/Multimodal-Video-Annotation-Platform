# Testing

## Local checks

The CI jobs use Python 3.12, PostgreSQL 16, FFmpeg (including ffprobe)
and Node 22. Start in the repository root with an activated Python environment.
Point `TEST_DATABASE_URL` at a disposable test database whose user can create
schemas. Never point tests at a study database.

```sh
python -m pip install -e "./backend[test]"
(cd backend && python -m pytest -q tests)
python -m pytest -q tests/test_processing.py processing/tests
(cd frontend && npm ci && npm run lint && npx tsc -b --noEmit && npm run build)
python backend/scripts/validate_study_exports.py backend/tests/fixtures/study-exports --approved-only
```

For the browser suite, use the [test stack](../../test-space/README.md).
The following runs include two independent analyses and a separate shared-clip
pilot that deliberately breaks one processing stage. Allow time for the first
model downloads. Run each command separately and check its exit status.

```sh
E2E_REAL_ANALYSIS=1 docker compose -f test-space/compose.yaml --profile e2e up --build --attach e2e --abort-on-container-exit --exit-code-from e2e e2e
docker compose -f test-space/compose.yaml logs --no-color backend frontend | python tests/e2e/check_playback_logs.py
docker compose -p annotation-sprint4-pilot -f test-space/compose.yaml -f test-space/sprint4-pilot.compose.yaml --profile e2e up --build --attach e2e --abort-on-container-exit --exit-code-from e2e e2e
```

Prefix a browser command with `E2E_BROWSER=firefox` to change the browser.
Keep Playwright reports and traces private. Failed-run traces can include
session credentials. See [the technical report](../technical-report.md) for
the exact browser coverage and [export checks](../study-exports.md) for
validating a set of approved submissions.

## Optional model tests

Set `RUN_WHISPER_SMOKE=1` for the backend suite with the `whisper` extra
installed. Set `RUN_OPENSMILE_SMOKE=1` for the processing suite with openSMILE
installed to check acoustic windows on generated variable-rate video.

The processing integration smoke test is opt-in and is skipped unless
`MULTIMODAL_SMOKE_VIDEO` points to a video file with an audio stream. Install the
optional ML dependencies and pose model as described in the
[processing guide](../processing.md). Use a disposable copy of a test clip
in a writable directory because the pipeline creates artifacts beside it.

```sh
MULTIMODAL_SMOKE_VIDEO=/path/to/video-with-audio.mp4 python -m pytest processing/tests/integration/test_pipeline_smoke.py
```

The smoke test runs MediaPipe Pose, openSMILE, and faster-whisper against that
video and checks tool status, decoded pose frames, and audio feature windows.
Transcript segments may be empty for clips without speech.
