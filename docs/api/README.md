# API documentation

FastAPI serves interactive documentation at `/docs` and the schema at
`/openapi.json`. The [OpenAPI snapshot](../../shared/api/openapi.json)
describes the study build. The sections below explain role restrictions,
revision selection and export semantics. Sign in with `POST /api/auth/login`
and send the access token as an HTTP Bearer credential. Avoid logging tokens
or including them in shared links.

To refresh the snapshot, rebuild and start the [study app](../../study/README.md)
and run the following from the repository root.

```sh
docker compose --env-file study/.env -f study/compose.yaml exec -T app \
  python -c 'from app.main import app; import json; print(json.dumps(app.openapi(), indent=2, ensure_ascii=False))' \
  > shared/api/openapi.json
```

Check the diff for unexpected API changes before committing.

## Study instructions

`GET /api/instructions/{role}` returns plain `text` and an integer `version`.
Annotators and reviewers can read their own role only. Administrators may read
either role and publish with `PUT` to the same URL using the last read version
and up to 10,000 characters. Blank text clears the instructions. A stale write
returns 409. Reload and reconcile the draft before trying again.

Startup adds the `role_instructions` table with one empty row per audience.
Existing instructions survive restarts. No backfill is required.

## Upload decisions

The administrator posts `upload`, optional `title` and `protocol_group` to
`POST /api/videos/upload`. Identical bytes always return 409 with
`code=duplicate_content`. Different bytes with an existing filename now return
409 with `code=filename_conflict` and the existing `video_id`. Filename checks
use the exact basename, including case. Skip by sending no further request,
or repeat the multipart request with `filename_action=keep_both` to create a
separate video ID. The original source, assignments and annotations stay intact.

## Automatic processing

These endpoints require an authenticated administrator.

| Endpoint | Behavior |
|---|---|
| `POST /api/videos/{video_id}/analysis` | Queues analysis for a playback-ready upload. A retry of a partial failure reuses successful stages from the job identified by `retry_of_job_id`. When there is no prior result to reuse, the worker runs the full pipeline. Returns 202 with the new job ID, or 409 while analysis or transcription is already active. |
| `GET /api/processing/jobs/{job_id}` | Returns the job type (`multimodal`, `transcription`, or `automatic_summary`), overall status, error and result. For multimodal jobs, the database result contains the transcript and processing metadata, including per-stage outcomes. |
| `GET /api/processing/jobs/{job_id}/transcript` | Returns a standalone or integrated Whisper transcript with `result.segments`, `result.language`, and the Whisper model when available. Status reflects the transcription stage, so successful speech output stays available after an unrelated stage fails. A summary job returns 404. |
| `POST /api/videos/{video_id}/transcription` | Returns an existing successful integrated transcript when available. Otherwise, queues standalone Whisper for a playback-ready upload. An active analysis or a known audio-free video returns 409 when there is no usable transcript. |
| `POST /api/videos/{video_id}/automatic-summary` | Queues a summary of the latest successful transcript containing speech. Returns 409 when there is no such transcript or a summary is already active. The summary records its source job ID. |

Jobs move from `QUEUED` to `RUNNING` and finish as `COMPLETED` or `FAILED`.
For administrators, `GET /api/videos` includes the latest job's
`analysis_stages` keyed by modality. Each value has a lowercase `status`, an
optional diagnostic in `reason` and a `reused` flag. The field is null for
other roles and jobs without a stage summary. Rebuild the worker to capture
new stage reasons. Earlier jobs retain their existing overall diagnostics.

For clients that historically read `result.segments` from the generic job
endpoint, a multimodal job with successful Whisper output also exposes that
field. Use the transcript endpoint for the individual stage's status.

## Research exports

Reviewers and administrators can download `GET /api/exports/csv` for one row
per human segment, and `GET /api/exports/json` for annotations grouped by
video and annotator. The JSON export includes a separate `automatic_outputs`
field per video.

Bulk research export version 1.1 adds the protocol group, annotation round, assignment
status and submission version. When creating an assignment, administrators can supply
a positive integer `annotation_round` (default 1). Existing assignments and unassigned
legacy drafts use round 1. The current assignment model supports one assignment per
video and annotator. Resubmission updates the submission version within that round.
Legacy drafts can have missing frame indices.

Administrators can select `?revision=current` (the default) for saved work or
`?revision=submitted` for the latest immutable submission from each author.
Reviewers receive submitted snapshots and requesting current drafts returns 403.
Each JSON contributor includes up to one saved whole-video summary, including
contributors who only saved a summary. Snapshot summary edit versions are null
for older submissions that did not record them. CSV includes only segment rows.
The [JSON schema](../../shared/schemas/annotation-export.schema.json) describes the download.

- If multimodal output or multiple job types exist, `automatic_outputs` is an
  object keyed by the available types. `multimodal` contains the complete
  normalized analysis artifact, including each modality, timestamps and stage
  outcomes. `transcription` and `automatic_summary` contain the latest
  completed standalone result of each type.
- A failed analysis with a saved partial result is eligible for export.
  Queued jobs and failures without output do not displace saved results.
  Once a retry publishes, its export contains the retained stages alongside
  the new stage results. `processing.reused_stages` lists the retained stages.
  An unavailable referenced artifact causes a 503 response.
- A video with just a standalone transcript or just a summary retains the
  original flat result shape. A video with no saved results has
  `automatic_outputs: null`.

## Shared-set agreement

`GET /api/exports/agreement` returns the shared videos, pairwise comparisons and
cross-video summaries visible to reviewers and administrators. Add a video ID to
the path for one report. An existing individual video has no eligible comparisons.
Use JSON exports with `revision=submitted` to reproduce the scores. Group by video
and study round, and use the latest submitted revision identified for each author.
A returned assignment contributes its submitted snapshot until the author resubmits.

* **Temporal overlap.** For each segment, take its best intersection-over-union
  with a segment from the other author, using seconds. An unmatched segment
  contributes zero. Average within each author, then average the two author
  means equally. This measures interval overlap and permits many-to-one matches.
* **Frame coverage.** For each displayed frame, each author gives one binary
  observation: covered by at least one segment, or uncovered. Frame intervals
  include the start and exclude the end. Raw percentage is the fraction of
  equal observations multiplied by 100. Cohen's kappa adjusts for chance using
  the two authors' coverage rates. Kappa is undefined when expected agreement
  is one. Missing frame boundaries prevent coverage scoring. Neither metric
  measures agreement on the wording of free-text descriptions.
* **Uncertainty.** For each author pair and round, average video-level overlap
  with equal video weights. At two or more videos, resample videos with replacement
  1,000 times using seed 42 and report the 2.5th and 97.5th nearest-rank percentiles.
  The interval is null for one video and can be unstable for a small shared set.

## Dashboard filters

The research dashboard downloads submitted CSV/JSON and displays agreement using
the same video ID, annotator ID, protocol group and current assignment status.
Agreements require two submitted annotators from the same round in the shared
set. Selecting a single annotator still returns their eligible records for download.
The filter query parameters are `video_id`, `annotator_id`, `protocol_group` and
`status`. Use `GET /api/exports/options` for video and annotator choices.

Administrators can choose a study set on upload (multipart field `protocol_group`,
default `individual`) or change an existing video's set in the video list.
`PATCH /api/videos/{video_id}/protocol-group` accepts a JSON `protocol_group`
of `shared` or `individual`. Changing the set affects subsequent reports.

## Whole-video summary benchmarks

After transcription, an administrator can queue a benchmark with
`POST /api/videos/{video_id}/automatic-summary`. Poll the returned job ID at
`GET /api/processing/jobs/{job_id}`. The resulting JSON includes the source
transcription job. Submitted human summaries and segment descriptions remain
separate data in the research export.

The backend accepts a chat-completions provider configured with
`LLM_SUMMARY_ENDPOINT` and `LLM_SUMMARY_MODEL`. Set `LLM_SUMMARY_PROVIDER` for
the recorded provider name and `LLM_SUMMARY_API_KEY` if authentication is needed.
Only the backend receives these settings. Configure an endpoint approved to receive
the source transcript, and recreate the backend container after changing its
environment. Unconfigured providers yield individual method outcomes in the export.

| Result key | Method |
|---|---|
| `traditional` | Selects longer source speech segments and presents them in chronological order. |
| `llm_extractive` | The provider selects source segment indices. The backend validates the selection and copies the original transcript words. |
| `llm` | The provider generates a whole-video abstractive summary from the transcript. |
| `traditional_abstractive` | An English-language baseline uses a template to describe speech structure and prominent content terms. Unsupported languages or insufficient lexical content have an explicit outcome. |

These are transcript-based comparisons. A visual event or gesture absent from the
transcript supplies no evidence for a summary. Read each method's status alongside
the summary when comparing results, including when a job completed with only some
methods available.
