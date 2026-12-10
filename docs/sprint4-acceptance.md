# Sprint 4 research pilot

The pilot exercises a shared-video annotation study with generated media and
separate browser sessions for the annotators, reviewer, and administrator.
FFmpeg generates the source clip locally. All account names, descriptions and
summaries in the evidence are synthetic. The run exercises the application,
database, worker, and browser.

## Reproduce the pilot

Run the [isolated Compose pilot](../test-space/README.md#sprint-4-research-pilot).
The command defaults to Chromium. Set `E2E_BROWSER=firefox` to run it in Firefox.
It downloads the configured Whisper model on first use. The worker's
face-stage configuration deliberately points at a pose model. This triggers a
real stage failure while allowing acoustic features and speech transcription to
complete. External LLM providers are disabled in this pilot.

The Playwright report contains the actual exported CSV, JSON, and a compact
reconciliation record. The test removes its own uploads and accounts. Agreement
is calculated independently from the export and compared with the reporting API.

## Recorded results

Chromium 156.0.8078.80 and Firefox 157.0 both passed and produced the same
measurements. The generated eight-second clip has 120 displayed frames. The first
four seconds use 100 ms frame intervals and the last four use 50 ms intervals. Both concurrent
segment saves returned 201, and both concurrent whole-video summary saves returned
200. Returning one submission preserved the other annotator's draft. The reviewer
approved submission revisions 3 and 1.

| Measurement | Observed value |
|---|---|
| Approved authors / exported CSV segments | 2 / 2 |
| Symmetric temporal overlap | 0.281690 |
| Raw frame coverage agreement | 40.0% |
| Cohen's kappa for binary frame coverage | −0.200 |
| Acoustic output | 8 windows with 25 descriptors each |
| Example mean loudness, opening silence / late tone | 0.00103 / 1.02456 |
| Failed extraction stage | Facial expressions |
| Successful summaries from the retained transcript | Traditional extractive and English lexical-template abstractive |

Both LLM methods recorded an explicit unavailable-provider failure. The JSON
downloaded in each browser validated against version 1.1 of the export schema.
The values above describe the scripted selections on this one clip. They are
unsuitable for estimating agreement among human participants.

## Verification scope

The research-output branches also passed the full backend suite, including a
separate run of the optional real-Whisper test, the processing suite with real
openSMILE and Whisper, frontend lint, TypeScript, the production build, and the
existing Chromium regression suite. Summary-provider success, invalid source
selections, and timeout behaviors are exercised with controlled provider
responses. A human evaluation on the selected ChaLearn subset is separate work.
