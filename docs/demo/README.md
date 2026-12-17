# Eight-minute platform demo

Open [the six slides](index.html) locally with `workspace.png` beside them.
Use **Previous** and **Next** or the arrow keys. **Notes** opens presenter
cues and sources. Escape closes them. The slides work offline.

## Before presenting

Use a fresh demo checkout and an unused Compose project. Keep participant
data and study credentials out of the demo. From the repository root, follow
the [study prerequisites](../../study/README.md#install-from-a-clean-checkout)
and run these commands in one POSIX shell. Allow time for model downloads.

```sh
python3 study/init.py
demo_stack() { docker compose --env-file study/.env -p annotation-demo -f study/compose.yaml "$@"; }
demo_stack up --build --wait
clips=$(mktemp -d "$HOME/annotation-demo.XXXXXXXX")
demo_stack exec -T app ffmpeg -nostdin -v error \
  -f lavfi -i 'testsrc2=size=320x180:rate=20:duration=8' \
  -f lavfi -i 'sine=frequency=660:sample_rate=16000:duration=6,adelay=2000' \
  -vf "select='if(lt(t,4),not(mod(n,2)),1)'" -fps_mode vfr \
  -c:v libx264 -pix_fmt yuv420p -c:a aac -movflags +faststart /tmp/shared.mp4
demo_stack cp app:/tmp/shared.mp4 "$clips/shared.mp4"
printf 'Demo clip in %s\n' "$clips"
```

1. Open [the app](http://127.0.0.1:8180) in four separate browser profiles.
   Sign in as administrator privately. Use **Register** in the other profiles
   for two synthetic annotators and a reviewer. Under **Pending users**, select
   **Annotator** for A and B and **Reviewer** for the third account. Click
   **Approve** for each. Sign in before sharing the screen.
2. In **Instructions**, save separate guidance for each role. Upload the
   [synthetic constant-rate clip](../../processing/tests/fixtures/benchmark/cfr.mp4)
   as **Individual**. Choose **Assign**, select A under **Find annotator** and
   confirm **Assign**. Rehearse one submission and approval on this clip using
   the steps below. Keep the generated shared clip for the live run.

## Live run

| Time | Show |
| --- | --- |
| 0–1 min | Open slides 1–2. Ask which frame begins at five seconds. The generated clip uses the pilot’s timing and a simpler soundtrack with two seconds of silence followed by a tone. |
| 1–2 min | As administrator, choose `shared.mp4` under **Videos**, set **Study set** to **Shared** and click **Upload**. Assign it separately to A and B. Wait for **Video status** to reach **COMPLETED**. Show **Stage details** when available. Automatic analysis runs separately. |
| 2–4 min | On slide 3, introduce the ranges below. Refresh each annotator’s dashboard. Only A sees the individual clip. Choose **Start** on the shared clip. Seek on the waveform and try **Next frame**. In each profile choose **+ New segment**, enter the range and both descriptions, then **Save segment**. Write a whole-video summary and **Save summary**. Reopen B’s draft with **Back to videos** and **Continue**. Only A should **Submit for review** and confirm. |
| 4–6 min | As reviewer, **Refresh queue** and open A’s **Review submission**. Enter “When does the tone begin?” and choose **Return for changes**. Verify B’s draft is unchanged. Refresh A’s dashboard, choose **Revise**, clarify the two-second transition, save and **Resubmit for review**. Have B submit too. Refresh the queue, open A and **Compare with another submission**. Choose **Approve annotation** for each author separately. |
| 6–7 min | From the review queue, open **Research reports**. Select the shared video, **All annotators**, **Shared** and **Approved**. Expect two authors, overlap 0.282, frame agreement 40.0% and kappa −0.200. Choose **Download CSV** and **Download JSON** with the same filters. Show two CSV rows and the separate automatic outputs in JSON. |
| 7–8 min | Return to slides 4–6. Explain why 30 frames included by both plus 18 omitted by both give 48 matches out of 120. The earlier pilot deliberately failed facial analysis. The live demo leaves the models unchanged. Human agreement still needs a participant study. |

| Author | Title | Start frame | Exclusive end | Video description | Audio description |
| --- | --- | ---: | ---: | --- | --- |
| A | Opening | 0 | 60 | A colored pattern moves. | Silence gives way to a tone. |
| B | Later section | 30 | 102 | The moving pattern continues. | A steady high tone plays. |

**Fallback.** If the app or media is unavailable, use the slides and the
[synthetic CSV](../../backend/tests/fixtures/study-exports/annotations.csv)
and [JSON](../../backend/tests/fixtures/study-exports/annotations.json).
Identify them as examples from the earlier scripted pilot. If live scores
differ, check the selected clip, frame boundaries and review filters before
claiming a match. Approval locks the submission.

**Afterward.** Record the tested revision, browser and OS, the checks actually
completed and any failures. Sign out of all profiles. Run `demo_stack stop`
in the same shell to preserve the demo volumes. Keep downloads outside Git.
