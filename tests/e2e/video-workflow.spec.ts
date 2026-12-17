import { test, expect } from '@playwright/test';
import { randomUUID } from 'node:crypto';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { deleteTestVideo } from './delete-test-video';

test('upload, play, annotate, reload, edit, and delete a video', async ({ page, request }) => {
  const tempDir = mkdtempSync(join(tmpdir(), 'video-e2e-'));
  const localVideo = join(tempDir, 'sample.mp4');
  const filename = `e2e-${randomUUID()}.mp4`;
  let token: string | null = null;

  try {
    execFileSync('ffmpeg', [
      '-v', 'error', '-f', 'lavfi', '-i', 'testsrc2=size=160x90:rate=10',
      '-f', 'lavfi', '-i', 'sine=frequency=440:sample_rate=16000',
      '-t', '3', '-c:a', 'aac', '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
      '-movflags', '+faststart', '-y', localVideo,
    ]);

    await page.goto('/');
    await expect(page.getByLabel('Email')).toBeVisible({ timeout: 10_000 });
    await page.getByLabel('Email').fill(process.env.TEST_ADMIN_EMAIL || 'admin@example.com');
    await page.getByLabel('Password').fill(process.env.TEST_ADMIN_PASSWORD || 'test-password-123');
    await page.getByRole('button', { name: 'Sign in' }).click();
    await expect(page.getByRole('heading', { name: 'Videos', exact: true })).toBeVisible();
    token = await page.evaluate(() => localStorage.getItem('access_token'));

    await page.locator('input[type="file"]').setInputFiles({
      name: filename, mimeType: 'video/mp4', buffer: readFileSync(localVideo),
    });
    await page.route('**/api/videos/upload', async (route) => {
      await new Promise((resolve) => setTimeout(resolve, 500));
      await route.continue();
    }, { times: 1 });
    const uploadResponse = page.waitForResponse(
      (response) => response.url().endsWith('/api/videos/upload') && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Upload', exact: true }).click();
    await expect(page.getByRole('progressbar', { name: 'Video upload progress' })).toBeVisible();
    await expect(page.getByRole('button', { name: 'Uploading...' })).toBeDisabled();
    const uploaded = await uploadResponse;
    expect(uploaded.status()).toBe(201);
    expect((await uploaded.json()).id).toBeTruthy();
    await expect(page.getByRole('status')).toContainText(`Video "${filename}" uploaded successfully.`);

    const row = page.getByRole('row').filter({ hasText: filename });
    await expect(row).toBeVisible();
    await expect(row.locator('.video-status')).toHaveText('COMPLETED', { timeout: 120_000 });

    await page.locator('input[type="file"]').setInputFiles({
      name: filename, mimeType: 'video/mp4', buffer: readFileSync(localVideo),
    });
    const duplicateResponse = page.waitForResponse(
      (response) => response.url().endsWith('/api/videos/upload') && response.request().method() === 'POST',
    );
    await page.getByRole('button', { name: 'Upload', exact: true }).click();
    expect((await duplicateResponse).status()).toBe(409);
    await expect(page.getByRole('alert')).toHaveText('This video has already been uploaded');

    await row.getByRole('button', { name: 'View', exact: true }).click();

    await expect(page.locator('video')).toBeVisible();
    await expect.poll(async () => page.locator('video').evaluate(
      (element) => (element as HTMLVideoElement).duration,
    )).toBeGreaterThan(2);
    const thumbnails = page.locator('.thumbnail-strip img');
    await expect(thumbnails).toHaveCount(12);
    await expect.poll(async () => thumbnails.evaluateAll(
      (images) => images.every((image) =>
        (image as HTMLImageElement).complete && (image as HTMLImageElement).naturalWidth > 0),
    )).toBe(true);

    await expect(page.getByRole('img', { name: 'Waveform with segment selection and playback position' })).toBeVisible();
    await page.getByLabel('Seek audio waveform').fill('1');
    await expect.poll(() => page.locator('video').evaluate((element) => (element as HTMLVideoElement).currentTime)).toBeCloseTo(1, 1);
    await page.getByRole('button', { name: '+ New segment' }).click();
    await page.getByLabel('Title').fill('Opening scene');
    await page.getByLabel('Video description').fill('A test pattern appears.');
    await page.getByLabel('Audio description').fill('A steady test tone plays.');

    await page.locator('.frame-timeline').scrollIntoViewIfNeeded();
    const timelineBox = await page.locator('.frame-timeline').boundingBox();
    const startBox = await page.locator('.start-handle').boundingBox();
    const endBox = await page.locator('.end-handle').boundingBox();
    if (!timelineBox || !startBox || !endBox) throw new Error('Timeline handles are missing');
    await page.mouse.move(startBox.x + startBox.width / 2, startBox.y + startBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(timelineBox.x + timelineBox.width * 0.25, startBox.y + startBox.height / 2, { steps: 5 });
    await page.mouse.up();
    await page.mouse.move(endBox.x + endBox.width / 2, endBox.y + endBox.height / 2);
    await page.mouse.down();
    await page.mouse.move(timelineBox.x + timelineBox.width * 0.75, endBox.y + endBox.height / 2, { steps: 5 });
    await page.mouse.up();
    const startTime = Number(await page.getByLabel('Start (seconds)').inputValue());
    const endTime = Number(await page.getByLabel('End (seconds)').inputValue());
    expect(startTime).toBeGreaterThan(0.3);
    expect(endTime).toBeGreaterThan(startTime);
    expect(endTime).toBeLessThan(3);

    await page.getByRole('button', { name: 'Save segment' }).click();
    await expect(page.getByRole('status')).toHaveText('Segment saved.');
    await page.getByLabel('Video summary').fill('A short test pattern video.');
    await page.getByRole('button', { name: 'Save summary' }).click();
    await expect(page.getByRole('status').filter({ hasText: 'Summary saved.' })).toBeVisible();
    await page.reload();
    await expect(page.getByRole('heading', { name: 'Videos', exact: true })).toBeVisible();
    await page.getByRole('row').filter({ hasText: filename }).getByRole('button', { name: 'View', exact: true }).click();
    await expect(page.getByLabel('Title')).toHaveValue('Opening scene');
    await expect(page.getByLabel('Video description')).toHaveValue('A test pattern appears.');
    await expect(page.getByLabel('Audio description')).toHaveValue('A steady test tone plays.');
    await expect(page.getByLabel('Video summary')).toHaveValue('A short test pattern video.');
    await expect(page.getByLabel('Start (seconds)')).toHaveValue(String(startTime));

    await page.getByLabel('Title').fill('Edited opening');
    page.once('dialog', (dialog) => dialog.dismiss());
    await page.getByRole('button', { name: '+ New segment' }).click();
    await expect(page.getByLabel('Title')).toHaveValue('Edited opening');
    await page.route('**/api/videos/*/segments/*', async (route) => {
      if (route.request().method() === 'PUT') await new Promise((resolve) => setTimeout(resolve, 500));
      await route.continue();
    }, { times: 1 });
    await page.getByRole('button', { name: 'Save segment' }).click();
    await expect(page.getByLabel('Title')).toBeDisabled();
    await expect(page.getByRole('status')).toHaveText('Segment saved.');
    await page.reload();
    await page.getByRole('row').filter({ hasText: filename }).getByRole('button', { name: 'View', exact: true }).click();
    await expect(page.getByLabel('Title')).toHaveValue('Edited opening');

    page.once('dialog', (dialog) => dialog.accept());
    await page.getByRole('button', { name: 'Delete segment' }).click();
    await expect(page.getByText('No saved segments yet.')).toBeVisible();

    await page.getByRole('button', { name: 'Back to videos' }).click();
    const second = join(tempDir, 'second.mp4');
    execFileSync('ffmpeg', ['-v', 'error', '-i', localVideo, '-c', 'copy', '-metadata', `comment=${filename}`, second]);
    const chooseSecond = async () => {
      await page.locator('input[type="file"]').setInputFiles({
        name: filename, mimeType: 'video/mp4', buffer: readFileSync(second),
      });
      await page.getByRole('button', { name: 'Upload', exact: true }).click();
      await expect(page.getByRole('group', { name: 'Existing filename' })).toBeVisible();
    };
    await chooseSecond();
    await page.getByRole('button', { name: 'Skip upload' }).click();
    await expect(page.getByRole('button', { name: 'Upload', exact: true })).toBeDisabled();
    await expect(row).toHaveCount(1);
    await chooseSecond();
    await page.getByLabel('Video name').fill('Alternate recording');
    const secondUpload = page.waitForResponse(response => response.url().endsWith('/api/videos/upload'));
    await page.getByRole('button', { name: 'Keep both' }).click();
    const secondId: string = (await (await secondUpload).json()).id;
    await expect(row).toHaveCount(2);
    const alternate = row.filter({ hasText: 'Alternate recording' });
    await expect(alternate).toContainText(secondId.slice(0, 8));
    const confirmation = page.waitForEvent('dialog');
    const clickDelete = alternate.getByRole('button', { name: 'Delete', exact: true }).click();
    const prompt = await confirmation;
    await prompt.dismiss();
    await clickDelete;
    expect(prompt.message()).toContain(secondId);
    expect(prompt.message()).toContain('Alternate recording');
    await expect(row).toHaveCount(2);
  } finally {
    try {
      if (token) {
        const headers = { Authorization: `Bearer ${token}` };
        const listed = await request.get('/api/videos', { headers });
        if (!listed.ok()) throw new Error(`Could not list test uploads (${listed.status()})`);
        const videos = await listed.json() as Array<{ id: string; filename: string }>;
        for (const uploadedVideo of videos.filter(video => video.filename === filename)) {
          await deleteTestVideo(request, uploadedVideo.id, headers);
        }
      }
    } finally {
      rmSync(tempDir, { recursive: true, force: true });
    }
  }
});

test('rejects an unsupported file before upload', async ({ page }) => {
  await page.goto('/');
  await page.getByLabel('Email').fill(process.env.TEST_ADMIN_EMAIL || 'admin@example.com');
  await page.getByLabel('Password').fill(process.env.TEST_ADMIN_PASSWORD || 'test-password-123');
  await page.getByRole('button', { name: 'Sign in' }).click();
  await expect(page.getByRole('heading', { name: 'Videos', exact: true })).toBeVisible();

  await page.locator('input[type="file"]').setInputFiles({
    name: 'document.pdf', mimeType: 'application/pdf', buffer: Buffer.from('not a video'),
  });
  await expect(page.getByRole('alert')).toHaveText('Only MP4 and MOV files are supported.');
  await expect(page.getByRole('button', { name: 'Upload', exact: true })).toBeDisabled();
});
