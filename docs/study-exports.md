# Check study exports

Run the [offline checker](../backend/scripts/validate_study_exports.py) from the
repository root using the Python environment with the backend test dependencies.
It reads local files, prints counts and check coverage, and exits with status 1
on the first mismatch. It never needs a database connection or login token.

## Try the synthetic example

```sh
python backend/scripts/validate_study_exports.py backend/tests/fixtures/study-exports --approved-only
```

The [example](../backend/tests/fixtures/study-exports) uses the [scripted
pilot](sprint4-acceptance.md) selections with replacement IDs, abbreviated
automatic output and a reconstructed agreement response. Two approved
submissions on one variable-frame-rate clip give two CSV rows and one pair.
The intersection spans 2 of 7.1 seconds. The authors agree on coverage of 48
of 120 frames, yielding 40% raw agreement and a kappa of −0.2. These figures
exercise the arithmetic and say nothing about human agreement.

## Check a study batch

Pause review changes while collecting a batch. As an authorized reviewer or
administrator, save these response bodies in a private directory outside the
repository. Keep participant names, videos, review details and raw exports
out of Git and logs. Apply identical video, author, protocol group and status
filters to all three requests. For an approved batch use the following paths.

| File | GET request |
| --- | --- |
| `annotations.json` | `/api/exports/json?revision=submitted&status=approved` |
| `annotations.csv` | `/api/exports/csv?revision=submitted&status=approved` |
| `agreement.json` | `/api/exports/agreement?status=approved` |

For independent source checks, save a `GET /api/reviews/{assignment_id}`
response per selected assignment as a separate JSON file under `reviews/`.
Use the detail endpoint because it includes the saved summary and segment
ownership. Under `timelines/`, save each `GET /api/videos/{video_id}/timeline`
response as `{video_id}.json`. Use a fresh directory per batch.

```sh
python backend/scripts/validate_study_exports.py "$BATCH" --approved-only \
  --timelines "$BATCH/timelines" --reviews "$BATCH/reviews"
```

The checker validates the [version 1.1 schema](../shared/schemas/annotation-export.schema.json),
matches every human segment to one CSV row, and checks authors, revisions,
summaries and half-open frame/time ranges. With timelines it checks displayed
timestamps within one microsecond and verifies alignment of available integrated
pose, face, gesture, waveform, acoustic and transcript records. It compares all
eligible shared pairs by round, including undefined kappa, and reproduces the
[summary and bootstrap rules](api/README.md#shared-set-agreement). Individual
videos contribute no comparisons. A zero pair count warrants checking the filters
and study coverage.

Omit `--approved-only` for submitted revisions across statuses. Omitted
`--reviews` or `--timelines` means the corresponding source was unchecked.
Use `--exports-only` only for archives without the agreement response. Each
JSON file is limited to 128 MiB. For larger sets, filter by video and record
that single-video runs cannot check the full cross-video interval.

Compare the counts against the assignment list. All downloads can omit the
same assignment. Check processing failures and missing outputs separately.
Record the revision, filters, counts and unresolved discrepancies in the
study log. If files disagree, collect a consistent batch again and investigate
any persistent mismatch before reporting results.
