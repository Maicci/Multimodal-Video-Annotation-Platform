# Local test space

This Docker Compose setup runs the frontend, API and CPU analysis worker with a private
PostgreSQL database and video storage. It uses test credentials and binds web
ports to your own computer only. Do not use it for real data or deployment.

## Start

1. Start Docker Desktop.
2. From the repository root, run:

   ```powershell
   docker compose -f test-space/compose.yaml up --build
   ```

3. Open the frontend at http://127.0.0.1:5173 and the API documentation at
   http://127.0.0.1:8000/docs. The API health check is at
   http://127.0.0.1:8000/api/health.

The test administrator is `admin@example.com` with password
`test-password-123`. Source edits are mounted into the containers, and the
frontend and backend reload when files change.

To stop, press Ctrl+C, then run
`docker compose -f test-space/compose.yaml down`. To erase only this test
space's database and uploaded videos, run
`docker compose -f test-space/compose.yaml down -v`.

In the frontend, sign in and upload an MP4 or MOV. **View** becomes available
when media preparation finishes. The separate analysis status goes from
`QUEUED` to `RUNNING` to `COMPLETED` or `FAILED`. The list refreshes automatically.
Open **View transcript** when speech extraction succeeds. Use **Retry analysis**
after a failed run or **Run analysis** for a video uploaded before this feature.
The [processing guide](../docs/processing.md) describes the outputs, model downloads
and restart behavior. Rebuild the worker after changing its code with
`docker compose -f test-space/compose.yaml up -d --build ml-worker`.

After a backend schema change, restart the backend with
`docker compose -f test-space/compose.yaml restart backend`. A video that already
shows a failed **video** status needs to be deleted and uploaded again.

To test annotation saving, open a completed video, choose **+ New segment**,
enter a title, time range, and description, then choose **Save segment**. Go
back to the video list and reopen the video; the saved segment should appear.
To remove one, select it and choose **Delete segment**.
While creating or editing a segment, drag the blue and orange bars on the
thumbnail timeline to set its start and end. The time inputs stay in sync.

After rebuilding the backend image, run the segment API test with
`docker compose -f test-space/compose.yaml exec backend python -m pytest backend/tests/api/test_segments_api.py`.
Run the frontend type check with
`docker compose -f test-space/compose.yaml exec frontend npx tsc -b --noEmit`,
then the production build with
`docker compose -f test-space/compose.yaml exec frontend npm run build`.

To run the full browser workflow in a fresh Playwright container, use
`docker compose -f test-space/compose.yaml --profile e2e up --build --abort-on-container-exit --exit-code-from e2e e2e`.
The browser tests check file type rejection, upload progress and disabled
controls while sending, successful upload and processing, duplicate filename
errors, playback, thumbnails, and segment changes. The backend tests also
cover authentication, MP4/MOV uploads, oversized files, storage failures,
and metadata failures. Run them with
`docker compose -f test-space/compose.yaml exec backend python -m pytest backend/tests -q`.
The browser command stops the Compose services when it finishes; restart the app with
`docker compose -f test-space/compose.yaml up -d` if you want to keep testing.

For an already running app, run the browser tests without stopping its services:

```powershell
docker compose -f test-space/compose.yaml --profile e2e run --rm --build --no-deps e2e
```

To exercise actual model inference, start the stack and run the two-upload browser test.
It uploads a silent variable-frame-rate clip and a clip with synthesized speech.
It checks each visual sample against the player's frame timeline, verifies the
recognized words and confirms that the two uploads have separate results.

```sh
docker compose -f test-space/compose.yaml --profile e2e run --rm --build --no-deps -e E2E_REAL_ANALYSIS=1 e2e npx playwright test --config=tests/e2e/playwright.config.ts --grep 'two uploads run independent automatic analyses'
```

Reports, screenshots and failure traces are saved under
`test-space/artifacts/chromium/`. See the [Sprint 2 acceptance report](../docs/sprint2-acceptance.md)
for the full workflow, synchronization measurements, Firefox command and known
usability observations.

## Sprint 4 research pilot

The [research acceptance pilot](../docs/sprint4-acceptance.md) uses a generated
VFR clip and a separate Compose project. The pilot override deliberately fails the
facial analysis stage and disables external summary providers. Use Docker Compose
2.24.4 or newer with the `!reset` override support.

```sh
docker compose -p annotation-sprint4-pilot -f test-space/compose.yaml -f test-space/sprint4-pilot.compose.yaml --profile e2e up --build --attach e2e --abort-on-container-exit --exit-code-from e2e e2e
```

The pilot writes its report and synthetic research downloads under
`test-space/artifacts/sprint4-pilot/`. The separate project uses its own database
and model cache, with no published frontend or backend ports.
