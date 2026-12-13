import { expect, test, type BrowserContext, type Page, type Route } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { copyFileSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { deleteTestVideo } from './delete-test-video';
import { verifyPilotExports } from './sprint4-exports';
import { makePilotClip } from './sprint4-media';

// Traces can contain authenticated network requests. Attach only the selected
// synthetic research downloads and the verification measurements.
test.use({ trace: 'off', screenshot: 'off', video: 'off' });

async function signIn(page: Page, email: string, password: string) {
  await page.goto('/');
  await page.getByLabel('Email', { exact: true }).fill(email);
  await page.getByLabel('Password', { exact: true }).fill(password);
  await page.getByRole('button', { name: 'Sign in', exact: true }).click();
  await expect(page.getByRole('button', { name: 'Sign out', exact: true })).toBeVisible();
  const token = await page.evaluate(() => localStorage.getItem('access_token'));
  if (!token) throw new Error('Pilot session could not be established');
  return { Authorization: `Bearer ${token}` };
}

async function openAssignment(page: Page, filename: string, action: string) {
  const row = page.locator('.list .row').filter({ hasText: filename });
  await row.getByRole('button', { name: action, exact: true }).click();
  await expect(page.getByLabel('End frame (exclusive)')).toBeVisible();
}

async function saveTogether(pages: Page[], path: string, method: string, button: string, status: number) {
  // Both independent browsers must have issued the request before either is
  // forwarded. No application response is mocked.
  let release!: () => void;
  const ready = new Promise<void>(resolve => { release = resolve; });
  let arrivals = 0;
  const match = (url: URL) => url.pathname === path;
  const barrier = async (route: Route) => {
    if (route.request().method() === method) {
      arrivals += 1;
      if (arrivals === pages.length) release();
      await ready;
    }
    await route.continue();
  };
  await Promise.all(pages.map(page => page.route(match, barrier)));
  try {
    const responses = await Promise.all(pages.map(async page => {
      const [response] = await Promise.all([
        page.waitForResponse(r => match(new URL(r.url())) && r.request().method() === method, { timeout: 15_000 }),
        page.getByRole('button', { name: button, exact: true }).click(),
      ]);
      return response.status();
    }));
    expect(arrivals).toBe(2);
    expect(responses).toEqual([status, status]);
    return responses;
  } finally {
    release();
    await Promise.all(pages.map(page => page.unroute(match, barrier)));
  }
}

async function submit(page: Page, label: string) {
  page.once('dialog', dialog => dialog.accept());
  await page.getByRole('button', { name: label, exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Submitted', exact: true })).toBeVisible();
  await expect(page.getByLabel('Video description')).toBeDisabled();
}

test('Sprint 4 pilot reconciles concurrent annotations, reviewed exports and partial ML results', async ({
  browser, browserName, page: adminPage, request,
}, testInfo) => {
  test.skip(process.env.E2E_SPRINT4_PILOT !== '1', 'Opt-in real-worker browser pilot');
  test.setTimeout(240_000);
  const tag = randomUUID();
  const directory = mkdtempSync(join(tmpdir(), 'sprint4-pilot-'));
  const filename = `sprint4-pilot-${tag}.mp4`;
  const source = join(directory, filename);
  const baseURL = process.env.BASE_URL || 'http://127.0.0.1:5173';
  const contexts: BrowserContext[] = [];
  const authorNames = ['Pilot annotator A', 'Pilot annotator B'];
  const titles = ['Opening, scene A', 'Scene B "overlap"'];
  const descriptions = ['A test pattern appears in the opening.', 'The pattern continues in the second interval.'];
  const summaries = ['The clip shows a pattern with silence and speech.', 'The pattern continues through speech into a steady tone.'];
  const accountIds: string[] = [];
  let admin: Record<string, string> | undefined;
  let videoId: string | undefined;
  try {
    for (let i = 0; i < 3; i++) contexts.push(await browser.newContext({ baseURL }));
    const [pageA, pageB, reviewPage] = await Promise.all(contexts.map(context => context.newPage()));
    const authorPages = [pageA, pageB];
    await makePilotClip(source, tag);
    admin = await signIn(adminPage, process.env.TEST_ADMIN_EMAIL || 'admin@example.com',
      process.env.TEST_ADMIN_PASSWORD || 'test-password-123');
    const names = [...authorNames, 'Pilot reviewer'];
    const emails = names.map((_, i) => `pilot-${i}-${tag}@example.com`);
    const password = 'synthetic-pilot-password';
    for (const [i, full_name] of names.entries()) {
      const created = await request.post('/api/users', { headers: admin, data: {
        email: emails[i], full_name, password, role: i < 2 ? 'annotator' : 'reviewer',
      } });
      expect(created.status()).toBe(201);
      accountIds.push((await created.json()).id);
    }
    const uploaded = await request.post('/api/videos/upload', { headers: admin, multipart: {
      upload: { name: filename, mimeType: 'video/mp4', buffer: readFileSync(source) },
    } });
    expect(uploaded.status()).toBe(201);
    const id: string = (await uploaded.json()).id;
    videoId = id;
    const base = `/api/videos/${id}`;
    const getJson = async (path: string, headers: Record<string, string>) => {
      const response = await request.get(path, { headers });
      expect(response.status()).toBe(200);
      return response.json();
    };
    expect((await request.patch(`${base}/protocol-group`, { headers: admin, data: { protocol_group: 'shared' } })).status()).toBe(204);
    for (const annotator_id of accountIds.slice(0, 2)) {
      expect((await request.post('/api/assignments', { headers: admin, data: { video_id: id, annotator_id } })).status()).toBe(200);
    }
    const video = async () => (await getJson('/api/videos', admin!)).find((v: { id: string }) => v.id === id);
    await expect.poll(async () => (await video()).status, { timeout: 60_000 }).toBe('COMPLETED');
    const { boundaries } = await getJson(`${base}/timeline`, admin) as { boundaries: number[] };
    const frameCount = boundaries.length - 1;
    const ranges = [[0, Math.floor(frameCount / 2)], [Math.floor(frameCount / 4), Math.floor(frameCount * 0.85)]];
    const [headersA, headersB, reviewer] = await Promise.all(
      [pageA, pageB, reviewPage].map((page, i) => signIn(page, emails[i], password)));
    await Promise.all(authorPages.map(async (page, i) => {
      await openAssignment(page, filename, 'Start');
      await page.getByRole('button', { name: '+ New segment' }).click();
      await page.getByLabel('End frame (exclusive)').fill(String(ranges[i][1]));
      await page.getByLabel('Start frame (inclusive)').fill(String(ranges[i][0]));
      await page.getByLabel('Title', { exact: true }).fill(titles[i]);
      await page.getByLabel('Video description').fill(descriptions[i]);
      await page.getByLabel('Audio description').fill(i === 0 ? 'Silence, then a speaking voice.' : 'Speech followed by a steady tone.');
    }));
    const segmentSaves = await saveTogether(authorPages, `${base}/segments`, 'POST', 'Save segment', 201);
    await Promise.all(authorPages.map(async (page, i) => {
      await expect(page.getByRole('status').filter({ hasText: 'Segment saved.' })).toBeVisible();
      await page.getByLabel('Video summary').fill(summaries[i]);
    }));
    const summarySaves = await saveTogether(authorPages, `${base}/summary`, 'PUT', 'Save summary', 200);
    await Promise.all(authorPages.map(async (page, i) => {
      await expect(page.getByRole('status').filter({ hasText: 'Summary saved.' })).toBeVisible();
      await page.reload();
      await openAssignment(page, filename, 'Continue');
      await expect(page.getByLabel('Title', { exact: true })).toHaveValue(titles[i]);
      await expect(page.getByLabel('Video summary')).toHaveValue(summaries[i]);
      await expect(page.locator('.segment-item')).toHaveCount(1);
    }));

    const reviewQueue = async () => (await getJson('/api/reviews', reviewer)).filter((r: { video_id: string }) => r.video_id === id);
    const decide = async (author: number, decision: 'returned' | 'approved') => {
      await reviewPage.goto('/');
      const row = reviewPage.locator('.review-queue li').filter({ hasText: filename }).filter({ hasText: authorNames[author] });
      await row.getByRole('button', { name: 'Review submission', exact: true }).click();
      await expect(reviewPage.getByRole('region', { name: 'Submitted summary' })).toContainText(summaries[author]);
      await expect(reviewPage.getByRole('button', { name: 'Save segment', exact: true })).toHaveCount(0);
      if (decision === 'returned') await reviewPage.getByLabel('Review comment').fill('Clarify the sound transition.');
      await reviewPage.getByRole('button', { name: decision === 'returned' ? 'Return for changes' : 'Approve annotation' }).click();
      await expect(reviewPage.getByText(`Review status: ${decision}`, { exact: true })).toBeVisible();
    };
    const draftB = await getJson(`${base}/annotation-session`, headersB);
    expect(draftB.status).toBe('in_progress');
    await pageB.getByLabel('Audio description').fill('The voice gives way to a sustained tone.');
    await submit(pageA, 'Submit for review');
    expect((await reviewQueue()).map((r: { author_id: string }) => r.author_id)).toEqual([accountIds[0]]);
    const reviewExport = await getJson(`/api/exports/json?revision=submitted&video_id=${id}`, reviewer);
    expect(reviewExport.videos[0].human_annotations.map((a: { annotator_id: string }) => a.annotator_id)).toEqual([accountIds[0]]);
    await decide(0, 'returned');
    expect(await getJson(`${base}/annotation-session`, headersB)).toEqual(draftB);
    await expect(pageB.getByLabel('Audio description')).toHaveValue('The voice gives way to a sustained tone.');
    await pageA.reload();
    await openAssignment(pageA, filename, 'Revise');
    await expect(pageA.getByRole('region', { name: 'Review history' })).toContainText('Clarify the sound transition.');
    await pageA.getByLabel('Audio description').fill('The opening silence is followed by a clearly audible voice.');
    for (const page of authorPages) {
      await page.getByRole('button', { name: 'Save segment', exact: true }).click();
      await expect(page.getByRole('status').filter({ hasText: 'Segment saved.' })).toBeVisible();
    }
    await submit(pageA, 'Resubmit for review');
    await decide(0, 'approved');
    await submit(pageB, 'Submit for review');
    await decide(1, 'approved');

    const queue = await reviewQueue();
    expect(queue).toHaveLength(2);
    const submissions = await Promise.all(queue.map((r: { id: string }) => getJson(`/api/reviews/${r.id}`, reviewer)));
    const submissionVersions = accountIds.slice(0, 2).map(id => submissions.find(s => s.author_id === id)?.submission_version);
    expect(submissionVersions).toEqual([3, 1]);
    expect(submissions.every(s => s.status === 'approved')).toBe(true);
    expect((await getJson(`${base}/annotation-session`, headersA)).status).toBe('approved');
    await expect.poll(async () => (await video()).analysis_status, { timeout: 120_000 }).toBe('FAILED');
    const analysisJob = (await video()).analysis_job_id;
    const queued = await request.post(`${base}/automatic-summary`, { headers: admin });
    expect(queued.status()).toBe(202);
    const summaryJob = await queued.json();
    expect(summaryJob.source_job_id).toBe(analysisJob);
    const jobPath = `/api/processing/jobs/${summaryJob.id}`;
    await expect.poll(async () => (await getJson(jobPath, admin!)).status, { timeout: 45_000 }).toBe('COMPLETED');
    const { result } = await getJson(jobPath, admin);
    expect(result.source_job_id).toBe(analysisJob);
    expect(result.traditional.status).toBe('completed');
    expect(result.llm.status).toBe('failed');
    expect(result.llm_extractive.status).toBe('failed');

    await reviewPage.getByRole('button', { name: 'Back to review queue' }).click();
    await reviewPage.getByRole('button', { name: 'Research reports', exact: true }).click();
    await reviewPage.getByLabel('Video', { exact: true }).selectOption(id);
    await expect(reviewPage.getByRole('heading', { name: filename, exact: true })).toBeVisible();
    const [individualReport] = await Promise.all([
      reviewPage.waitForResponse(response => {
        const url = new URL(response.url());
        return url.pathname === '/api/exports/agreement' && url.searchParams.get('protocol_group') === 'individual'
          && url.searchParams.get('video_id') === id;
      }),
      reviewPage.getByLabel('Protocol group', { exact: true }).selectOption('individual'),
    ]);
    expect(individualReport.status()).toBe(200);
    expect((await individualReport.json()).videos).toEqual([]);
    await expect(reviewPage.getByText('Individual videos are eligible for download. Agreement is calculated on shared videos.')).toBeVisible();
    await reviewPage.getByRole('button', { name: 'Back to dashboard' }).click();
    await expect(reviewPage.getByRole('heading', { name: 'Annotation reviews' })).toBeVisible();

    await adminPage.getByRole('button', { name: 'Research reports', exact: true }).click();
    await adminPage.getByLabel('Video', { exact: true }).selectOption(id);
    await adminPage.getByLabel('Status', { exact: true }).selectOption('approved');
    await expect(adminPage.getByRole('heading', { name: filename, exact: true })).toBeVisible();
    const agreement = await getJson(`/api/exports/agreement/${id}`, reviewer);
    mkdirSync(testInfo.outputDir, { recursive: true });
    const download = async (format: 'csv' | 'json') => {
      const [file] = await Promise.all([adminPage.waitForEvent('download'),
        adminPage.getByRole('button', { name: `Download ${format.toUpperCase()}`, exact: true }).click()]);
      // Keep unverified downloads outside the report until the dataset and
      // account identities have been reconciled.
      const path = join(directory, `annotations.${format}`);
      await file.saveAs(path);
      return readFileSync(path, 'utf8');
    };
    const csvText = await download('csv');
    const jsonText = await download('json');
    const credentials = [admin, headersA, headersB, reviewer].map(h => h.Authorization.slice('Bearer '.length));
    credentials.push(password, process.env.TEST_ADMIN_PASSWORD || 'test-password-123');
    expect(credentials.some(value => value && (jsonText.includes(value) || csvText.includes(value)))).toBe(false);
    expect(JSON.parse(jsonText).videos.map((v: { source_filename: string }) => v.source_filename)).toEqual([filename]);
    const verified = verifyPilotExports({ csvText, jsonText, videoId: id, submissions, boundaries, agreement });
    for (const format of ['csv', 'json']) {
      const path = testInfo.outputPath(`annotations.${format}`);
      copyFileSync(join(directory, `annotations.${format}`), path);
      await testInfo.attach(`Synthetic ${format.toUpperCase()} export`, { path,
        contentType: format === 'csv' ? 'text/csv' : 'application/json' });
    }
    const evidence = {
      filename, browser_name: browserName, browser_version: browser.version(),
      segment_save_statuses: segmentSaves, summary_save_statuses: summarySaves,
      approved_submission_versions: submissionVersions, peer_draft_unchanged_after_return: true,
      reviewer_individual_group_excluded: true,
      processing_status: 'FAILED', summary_source_verified: true, verification: verified,
    };
    const evidencePath = testInfo.outputPath('verification.json');
    writeFileSync(evidencePath, JSON.stringify(evidence, null, 2));
    await testInfo.attach('Pilot verification', { path: evidencePath, contentType: 'application/json' });
  } finally {
    try {
      if (admin && videoId) await deleteTestVideo(request, videoId, admin);
    } finally {
      try {
        const deletions = await Promise.allSettled(accountIds.map(id => request.delete(`/api/users/${id}`, { headers: admin })));
        expect(deletions.map(result => result.status === 'fulfilled' ? result.value.status() : 0)).toEqual(accountIds.map(() => 204));
      } finally {
        try { await Promise.all(contexts.map(context => context.close())); }
        finally { rmSync(directory, { recursive: true, force: true }); }
      }
    }
  }
});
