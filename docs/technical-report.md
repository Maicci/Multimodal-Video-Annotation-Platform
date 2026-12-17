# Sprint 5 technical report

**17 December 2026 · Application revision `a6c0f81` · Local rehearsal passed**

The team can rehearse the full workflow on generated media. Release approval
remains open. No approved ChaLearn subset or participant records were available
for this evaluation. All counts and measurements below describe synthetic tests.

## What the platform records

The [study installation](../study/README.md) serves the compiled React client
and FastAPI from one loopback address. Only the app port is published. The API
checks the signed-in account and its role. It checks assignments before granting
annotators video access. A five-minute media token is scoped to a user and video.
Reviewers can inspect submitted snapshots while the author continues working on
a returned draft. Administrators manage users, study sets, assignments, guidance
and processing jobs.

PostgreSQL 16 holds eight application tables. The [initialization code](../backend/app/db/database.py)
creates missing tables and applies the supported updates at startup.

| Tables | Responsibility and constraints |
| --- | --- |
| `users`, `role_instructions` | Account status, role and password hash. Instructions have one plain-text row per audience and an edit version. |
| `videos`, `processing_jobs` | Source ID, filename, content hash, storage paths, study set and timeline metadata. Job rows contain stage outcomes, source or retry references and result metadata. |
| `video_assignments`, `annotation_review_events` | One assignment per author and video, with a round, workflow status and version. Events record actions and comments. Submission events retain snapshots keyed by assignment and version. |
| `segments`, `video_summaries` | Author-owned intervals with visual and audio descriptions, plus one summary per author and video. Edit versions detect stale writes. |

Original media and derived files share a private volume. A database dump alone
cannot recover the videos or analysis artifacts. The CPU worker claims queued
jobs under a PostgreSQL session lock. A replacement worker can reclaim interrupted
jobs. Retrying a partial analysis can reuse completed stages. The admin list shows
the latest available stage status, reason and reuse flag. Historical jobs may
lack stage reasons until a new analysis runs.

The [timeline](architecture/temporal-alignment.md) uses FFprobe presentation
timestamps for displayed frames. Each segment includes its start frame and
excludes its end frame. The final boundary can equal the frame count. Audio
windows and transcript segments retain their original seconds even when a
boundary falls inside a displayed frame. Use seconds for exact time overlap.

## Evidence from the rehearsal

The tests used disposable Docker projects, Python 3.12, PostgreSQL 16 and
headless Playwright browsers on Ubuntu 24.04 arm64. Browser checks used
1280 × 720 by default and included layout checks at 869 × 1058 and 390 × 720.
The [test guide](development/testing.md) lists the commands and prerequisites.

| Check | Result |
| --- | --- |
| Backend and persistence | 158 passed with real Whisper enabled, including role restrictions, stale edits, export consistency and duplicate uploads. |
| Processing | 32 passed in the standard suite. Both optional tests then passed in an offline ML worker with cached models. |
| Frontend | ESLint, TypeScript and the Vite production build passed. |
| Chromium | 13 regression tests passed. The separately configured shared-video pilot also passed. Playback log checks found no exposed credentials. |
| Firefox | Nine targeted checks passed for registration, assignments, conflicting edits, instructions, review, timing and uploads. The pilot also passed. |
| Compiled study app | Seven Chromium checks passed against the built app, including reviewer approval, assignment, review, repeated filenames and both timing fixtures. |
| Presentation | The generated demo clip had 120 frames over eight seconds and two seconds of initial silence. All six slides, notes and keyboard navigation worked offline. |

### Playback accuracy

The [browser test](../tests/e2e/sprint2-acceptance.spec.ts) samples the rendered
waveform and timeline against the media clock. It also checks the independent
FFprobe reference, repeated edits, first and last boundaries, saving and
reopening. These are maximum observed errors in the final regression run.

| Browser | Clip | Frames | Seek error | Playback error |
| --- | --- | ---: | ---: | ---: |
| Chromium 156.0.8078.80 | Constant 25 fps | 200 | 0.003 ms | 18.964 ms |
| Chromium 156.0.8078.80 | Variable 10 then 30 fps | 160 | 0.003 ms | 20.346 ms |
| Firefox 157.0 | Constant 25 fps | 200 | 0.0021 ms | 44.840 ms |
| Firefox 157.0 | Variable 10 then 30 fps | 160 | 0.0021 ms | 47.091 ms |

All observations met the 50 ms seek and 100 ms playback limits. The measurements
cover the UI and browser media clock. They cannot establish speaker latency,
physical display timing or performance on other devices and codecs.

### Review, processing and recovery

- **Independent work.** Two authors saved concurrently on a shared clip.
  Returning one submission preserved the other draft. The reviewer saw submitted
  revisions and approved revisions 3 and 1. Stale edits produced conflicts.
  See the [review workflow](review-workflow.md) and [scripted pilot](sprint4-acceptance.md).
- **Partial failure.** The pilot deliberately supplied an incompatible face
  model. Transcription, eight acoustic windows and reviewed exports remained
  available. A [restart and retry test](../backend/tests/api/test_analysis_stage_retry.py)
  exercised persisted jobs and real files with controlled model results.
  Separate browser checks exercised two real analyses.
- **Recovery.** With both writers stopped, a PostgreSQL dump and a media archive
  were checksummed and restored to new volumes. One shared clip, one individual
  clip and three approved submissions survived. Playback bytes, timelines,
  review history and both downloads matched after normalizing the JSON generation
  time. The copy accepted its own sessions and rejected the original access
  and media tokens after assigning a separate signing key.
- **Reconciliation.** The [offline validator](study-exports.md) checked both
  restored videos, three CSV segments and one eligible author pair against
  the reviews, timelines and agreement report. In the separate pilot both
  browsers reproduced 0.281690 temporal overlap, 40% frame coverage agreement
  and a kappa of −0.200. These numbers reflect the scripted interval choices.
- **Processing cost.** [Two repeats per fixture](study-benchmarks.md) completed
  all eight valid attempts in a mean of 0.889 seconds. Peak Python process
  memory was 770.3 MiB. Both corrupt controls were rejected. The extractive and
  template summaries ran. The two LLM methods reported an unavailable provider.
  No transcripts were sent to an external provider.

## Upgrade and release decision

Back up existing study data before upgrading. Rebuild the app and worker
together. Startup adds the instructions table and two empty rows without
replacing saved instructions. Upload clients must handle a new 409 response
for different content under an existing filename. An explicit keep-both
request creates a separate video. See the [API guide](api/README.md).

Before release, record the following evidence in the restricted study log.

1. The study lead confirms usage terms, participant access, retention and clip
   selection. Schedule about ten shared clips and ten individual clips per
   annotator. Keep identifiers and source files outside Git.
2. The team runs independent sessions and records participant counts, completion,
   skips, usability observations and defects. Reconcile approved exports and
   agreement with the assignment register. Investigate every discrepancy.
3. The ML lead repeats the measurements on permitted material and compares
   summaries with human work. Use an external provider only with authorization
   for that transcript. Record methods that remain unavailable.
4. A teammate independently follows the [setup guide](../study/README.md) and
   [demo script](demo/README.md) from an empty installation. Record the revision,
   OS, browser and outstanding defects. Obtain release approval before tagging
   or publishing.
