# Measure processing and compare summaries

## Run the selected clips

Use the [study setup](../study/README.md) with the approved clips in a private
directory. Keep synthetic controls and deliberately corrupt files in separate
runs. Prepare the model cache on synthetic audio first. Record the code revision,
CPU model, memory limit, cache state and the mapping from sorted source filenames
to clip numbers in the restricted study log.

The following example uses the default study project, its built worker image and
its cached `tiny` model. Set `CLIPS` and `REPORTS` to separate existing absolute
directories outside the checkout. Adjust the project, model volume and model name
if the study uses different settings. Run from the repository root.

```sh
worker_image=$(docker compose --env-file study/.env -f study/compose.yaml images -q worker)
docker run --rm --network none \
  --mount "type=bind,source=$PWD/scripts,target=/workspace/scripts,readonly" \
  --mount "type=bind,source=$CLIPS,target=/clips,readonly" \
  --mount "type=bind,source=$REPORTS,target=/reports" \
  --mount type=volume,source=annotation-study_models,target=/workspace/models,readonly \
  -e HF_HUB_OFFLINE=1 -e WHISPER_CACHE_DIR=/workspace/models -e WHISPER_MODEL=tiny \
  "$worker_image" python -m scripts.benchmark_processing /clips \
  --repeats 2 --output /reports/metrics.json
```

The command reads MP4, MOV, MKV and WebM files directly inside the input
directory, ignoring symlinks. Each repeat builds a displayed-frame timeline and
uses a fresh temporary directory for extracted data. The JSON report uses
`clip-001`, `clip-002` and so on in filename order. It excludes filenames, raw
exceptions, transcripts and landmarks. Protect the report and any tool logs.
A missing cached model can produce a failure even when the script writes a report.

## Interpret the version 2 report

- Each clip retains every attempt under `runs`. A clip is successful only if all
  repeats completed. `mixed` counts clips with both successful and failed runs.
  Overall success rate and mean wall time include all attempts. Clip-level time
  averages and ranges use completed attempts only. Wall time includes timeline
  extraction, model initialization and cleanup.
- Each stage reports completed, failed, unavailable, skipped and unreported
  (`not_run`) counts. Its success rate is completed divided by completed plus
  failed plus unavailable. An empty denominator gives `null`. Inspect
  `partial` even on completed attempts. Missing audio can skip three stages.
- `peak_rss_mb` is the Linux Python process high-water mark in MiB across the
  run. It excludes separate FFmpeg processes and is null where unavailable.
  The environment records package versions, model and pipeline checksums, and
  the Whisper selection. Keep the identity of a `custom` model in the private log.
  The [pipeline guide](processing.md) covers sampling and feature extraction.

## Compare whole-video summaries

Use the [checked approved submissions](study-exports.md) and existing automatic
outputs. The benchmark command has no LLM step. Only use a provider approved
for the transcript when generating separate [summary jobs](api/README.md#whole-video-summary-benchmarks).

For each video, compare each approved `video_summaries` entry with
`automatic_outputs.automatic_summary`. Record the submission version, source
transcript job, language, provider, model and configuration. Check all four
methods separately (`traditional`, `traditional_abstractive`, `llm_extractive`
and `llm`). Count unsupported languages, skips, disabled providers, timeouts and
other failures separately. For completed outputs, compare key spoken points,
omissions and unsupported claims against the same transcript. Check selected
quotations against their source segments. Record visual-only events separately
because the automatic methods use speech alone. Publish only permitted examples.

## Synthetic reference run · 17 December 2026

The [recorded measurements](sprint5-benchmark.json) use two runs of each
eight-second fixture in the repository's benchmark directory plus a corrupt
control. The Linux arm64 worker had eight logical CPUs, cached Whisper tiny
and networking disabled. The report records library versions and checksums.

| Clip ID | Input | Completed | Mean time for completed runs |
| --- | --- | ---: | ---: |
| 001 | Constant frame rate | 2/2 | 1.298 s |
| 002 | Corrupt control | 0/2 | — |
| 003 | MOV | 2/2 | 0.881 s |
| 004 | Silent | 2/2 | 0.469 s |
| 005 | Variable frame rate | 2/2 | 0.909 s |

All eight valid runs completed in a mean of 0.889 s. Both corrupt inputs were
rejected before analysis. All six audio-bearing runs completed transcription,
waveform and acoustic analysis. Both silent runs skipped those stages.
Peak process memory was 770.3 MiB. Stage completion alone says nothing about
the accuracy of a detected gesture or a transcript.

The earlier [shared-video pilot](sprint4-acceptance.md) illustrates one
limitation. A scripted annotator described the pattern, silence and speech.
The extractive method copied “Hello world, this is a test of videonadation.”
The template reported that the transcript mentioned “hello” and “world”.
The extractive output preserved the transcription error and neither method
described the picture. Both LLM methods reported an unavailable provider.
These examples cannot establish performance on ChaLearn participants' work.
