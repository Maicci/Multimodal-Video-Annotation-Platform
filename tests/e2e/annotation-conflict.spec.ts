import { expect, test, type Page } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { readFileSync } from 'node:fs';
import { deleteTestVideo } from './delete-test-video';
import { makePilotClip } from './sprint4-media';

test('two annotator sessions edit the same saved revision', async ({ browser, page, request, baseURL }, testInfo) => {
  const tag = randomUUID();
  const filename = `conflict-${tag}.mp4`;
  const email = `annotator-${tag}@example.com`;
  const password = randomUUID();
  const initialSummary = 'The pattern moves across the screen.';
  const edits = ['The pattern changes during speech.', 'The pattern continues into the tone.'];
  const adminLogin = await request.post('/api/auth/login', { data: {
    email: process.env.TEST_ADMIN_EMAIL || 'admin@example.com',
    password: process.env.TEST_ADMIN_PASSWORD || 'test-password-123',
  } });
  expect(adminLogin.status()).toBe(200);
  const headers = { Authorization: `Bearer ${(await adminLogin.json()).access_token}` };
  const secondSession = await browser.newContext({ baseURL });
  let userId: string | undefined;
  let videoId: string | undefined;

  async function signIn(target: Page) {
    await target.goto('/');
    await target.getByLabel('Email', { exact: true }).fill(email);
    await target.getByLabel('Password', { exact: true }).fill(password);
    await target.getByRole('button', { name: 'Sign in', exact: true }).click();
  }

  function openAssignment(target: Page, action: 'Start' | 'Continue') {
    return target.locator('.list .row').filter({ hasText: filename })
      .getByRole('button', { name: action, exact: true }).click();
  }

  try {
    const user = await request.post('/api/users', { headers, data: {
      email, password, full_name: 'Revision conflict test', role: 'annotator',
    } });
    expect(user.status()).toBe(201);
    userId = (await user.json()).id;
    const source = testInfo.outputPath(filename);
    makePilotClip(source, tag);
    const upload = await request.post('/api/videos/upload', { headers, multipart: {
      upload: { name: filename, mimeType: 'video/mp4', buffer: readFileSync(source) },
    } });
    expect(upload.status()).toBe(201);
    videoId = (await upload.json()).id;
    await expect.poll(async () => {
      const videos = await (await request.get('/api/videos', { headers })).json();
      return videos.find((video: { id: string }) => video.id === videoId)?.status;
    }, { timeout: 120_000 }).toBe('COMPLETED');
    expect((await request.post('/api/assignments', { headers, data: { video_id: videoId, annotator_id: userId } })).ok()).toBe(true);

    const summaryPath = `/api/videos/${videoId}/summary`;
    async function saveSummary(target: Page) {
      const [response] = await Promise.all([
        target.waitForResponse(r => new URL(r.url()).pathname === summaryPath && r.request().method() === 'PUT'),
        target.getByRole('button', { name: 'Save summary', exact: true }).click(),
      ]);
      return response;
    }

    await signIn(page);
    await openAssignment(page, 'Start');
    await page.getByLabel('Video summary').fill(initialSummary);
    const initialSave = await saveSummary(page);
    expect(initialSave.status()).toBe(200);
    const savedVersion: number = (await initialSave.json()).version;
    expect(savedVersion).toBeGreaterThan(0);
    await expect(page.getByRole('status')).toContainText('Summary saved.');

    const secondPage = await secondSession.newPage();
    const pages = [page, secondPage];
    await Promise.all([page.reload(), signIn(secondPage)]);
    await Promise.all(pages.map(async (target, index) => {
      await openAssignment(target, 'Continue');
      await expect(target.getByLabel('Video summary')).toHaveValue(initialSummary);
      await target.getByLabel('Video summary').fill(edits[index]);
    }));
    const responses = await Promise.all(pages.map(saveSummary));
    for (const [index, response] of responses.entries()) {
      expect(response.request().postDataJSON()).toEqual({ summary: edits[index], version: savedVersion });
    }
    expect(responses.map(r => r.status()).sort()).toEqual([200, 409]);
    const winningIndex = responses.findIndex(r => r.status() === 200);
    const conflictPage = pages[1 - winningIndex];
    await expect(pages[winningIndex].getByRole('status')).toContainText('Summary saved.');
    await expect(conflictPage.getByRole('status')).toContainText('This summary changed in another session.');
    // The losing editor still has unsaved text. Confirm the browser's reload prompt.
    conflictPage.once('dialog', dialog => dialog.accept());
    await Promise.all(pages.map(async target => {
      await target.reload();
      await openAssignment(target, 'Continue');
      await expect(target.getByLabel('Video summary')).toHaveValue(edits[winningIndex]);
    }));
  } finally {
    await secondSession.close();
    try {
      if (videoId) await deleteTestVideo(request, videoId, headers);
    } finally {
      if (userId) expect((await request.delete(`/api/users/${userId}`, { headers })).status()).toBe(204);
    }
  }
});
