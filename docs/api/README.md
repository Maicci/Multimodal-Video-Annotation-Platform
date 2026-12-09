# API documentation

The FastAPI application exposes the prototype API and generated OpenAPI
documentation at `/docs` while running locally. The shared OpenAPI snapshot
belongs in `shared/api/openapi.json`.

## Automatic processing

These endpoints require an authenticated administrator.

| Endpoint | Behavior |
|---|---|
| `POST /api/videos/{video_id}/analysis` | Queues full multimodal analysis for a playback-ready upload. Use this to retry analysis or process an older upload. Returns 202 with the job ID, or 409 while analysis or transcription is already active. |
| `GET /api/processing/jobs/{job_id}` | Returns the job type (`multimodal`, `transcription`, or `automatic_summary`), overall status, error and result. For multimodal jobs, the database result contains the transcript and processing metadata, including per-stage outcomes. |
| `GET /api/processing/jobs/{job_id}/transcript` | Returns a standalone or integrated Whisper transcript with `result.segments`, `result.language`, and the Whisper model when available. Status reflects the transcription stage, so successful speech output stays available after an unrelated stage fails. A summary job returns 404. |
| `POST /api/videos/{video_id}/transcription` | Returns an existing successful integrated transcript when available. Otherwise, queues standalone Whisper for a playback-ready upload. An active analysis or a known audio-free video returns 409 when there is no usable transcript. |
| `POST /api/videos/{video_id}/automatic-summary` | Queues a summary of the latest successful transcript containing speech. Returns 409 when there is no such transcript or a summary is already active. The summary records its source job ID. |

Jobs move from `QUEUED` to `RUNNING` and finish as `COMPLETED` or `FAILED`.
For clients that historically read `result.segments` from the generic job
endpoint, a multimodal job with successful Whisper output also exposes that
field. Use the transcript endpoint for the individual stage's status.

## Research exports

Reviewers and administrators can download `GET /api/exports/csv` for one row
per human segment, and `GET /api/exports/json` for annotations grouped by
video and annotator. The JSON export includes a separate `automatic_outputs`
field per video.

- If multimodal output or multiple job types exist, `automatic_outputs` is an
  object keyed by the available types. `multimodal` contains the complete
  normalized analysis artifact, including each modality, timestamps and stage
  outcomes. `transcription` and `automatic_summary` contain the latest
  completed standalone result of each type.
- A failed analysis with a saved partial result is eligible for export.
  Queued jobs and failures without output do not displace saved results.
  An unavailable referenced artifact causes a 503 response.
- A video with just a standalone transcript or just a summary retains the
  original flat result shape. A video with no saved results has
  `automatic_outputs: null`.
