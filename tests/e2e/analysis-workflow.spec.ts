import { expect, test } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';
import { deleteTestVideo } from './delete-test-video';

test('admin can backfill and retry analysis while playback stays available', async ({ page }) => {
  const videoId = randomUUID();
  const legacyJob = randomUUID();
  let analysisJob: string | null = null;
  let transcriptJob: string | null = null;
  let transcriptStatus: string | null = null;
  let analysisStatus: string | null = null;
  let stages: Record<string, { status: string; reason: string | null; reused: boolean }> | null = null;
  let error: string | null = null;
  let starts = 0;
  await page.addInitScript(() => localStorage.setItem('access_token', 'test-session'));
  await page.route('**/api/auth/me', route => route.fulfill({ json: { role: 'administrator' } }));
  await page.route('**/api/videos', route => route.fulfill({ json: [{
    id: videoId, title: 'Archived interview', filename: 'interview.mp4', size_bytes: 4096,
    status: 'COMPLETED', uploaded_at: '2025-01-01T00:00:00Z', duration: 2,
    analysis_status: analysisStatus, analysis_job_id: analysisJob, analysis_error: error,
    analysis_stages: stages,
    transcription_status: transcriptStatus, transcription_job_id: transcriptJob,
  }] }));
  await page.route(`**/api/videos/${videoId}/transcription`, route => {
    expect(route.request().method()).toBe('POST');
    transcriptJob = legacyJob;
    transcriptStatus = 'QUEUED';
    return route.fulfill({ status: 202, json: { id: legacyJob, status: transcriptStatus } });
  });
  await page.route(`**/api/videos/${videoId}/analysis`, async route => {
    expect(route.request().method()).toBe('POST');
    expect(route.request().headers().authorization).toBe('Bearer test-session');
    starts += 1;
    if (starts === 2) {
      await route.fulfill({ status: 503, json: { detail: 'Analysis is temporarily unavailable.' } });
      return;
    }
    analysisJob = randomUUID();
    analysisStatus = 'QUEUED';
    stages = null;
    error = null;
    await route.fulfill({ status: 202, json: { id: analysisJob, status: analysisStatus } });
  });

  await page.goto('/');
  const row = page.getByRole('row').filter({ hasText: 'Archived interview' });
  const view = row.getByRole('button', { name: 'View', exact: true });
  const transcribe = row.getByRole('button', { name: 'Transcribe audio' });
  const run = row.getByRole('button', { name: 'Run analysis' });
  await transcribe.click();
  await expect(row.getByText('Transcription: QUEUED')).toBeVisible();
  await expect(run).toBeDisabled();
  await expect(transcribe).toBeDisabled();
  transcriptStatus = 'FAILED';
  await expect(run).toBeEnabled({ timeout: 10_000 });
  await run.click();
  await expect(row.getByText('QUEUED', { exact: true })).toBeVisible();
  await expect(row.getByRole('button', { name: 'Transcribe audio' })).toHaveCount(0);
  await expect(row.getByRole('button', { name: 'Run analysis' })).toHaveCount(0);
  await expect(view).toBeEnabled();

  analysisStatus = 'RUNNING';
  await expect(row.getByText('RUNNING', { exact: true })).toBeVisible({ timeout: 10_000 });
  await expect(view).toBeEnabled();
  analysisStatus = 'FAILED';
  error = 'Pose processing failed.';
  stages = {
    pose: { status: 'failed', reason: 'Check the pose model and video decoding.', reused: false },
    gestures: { status: 'skipped', reason: 'Pose landmarks are unavailable', reused: false },
    transcripts: { status: 'completed', reason: null, reused: false },
  };
  transcriptJob = analysisJob;
  transcriptStatus = 'COMPLETED';
  await expect(row.getByText(error)).toBeVisible({ timeout: 10_000 });
  const stageDetails = row.getByText('Stage details', { exact: true });
  await stageDetails.click();
  const pose = row.getByRole('listitem').filter({ has: page.getByText('Pose', { exact: true }) });
  await expect(pose).toContainText('failed');
  await expect(pose).toContainText('Check the pose model and video decoding.');
  await expect(row.getByRole('listitem').filter({ hasText: 'Gestures' })).toContainText('Pose landmarks are unavailable');
  await expect(row.getByRole('button', { name: 'View transcript' })).toBeEnabled();
  const retry = row.getByRole('button', { name: 'Retry analysis' });
  await retry.click();
  await expect(row.getByRole('alert')).toHaveText('Analysis is temporarily unavailable.');
  await expect(pose).toContainText('failed');
  await retry.click();
  await expect(row.getByText('QUEUED', { exact: true })).toBeVisible();
  await expect(row.getByRole('alert')).toHaveCount(0);
  await expect(row.getByRole('button', { name: 'View transcript' })).toBeEnabled();
  await expect(stageDetails).toHaveCount(0);
  analysisStatus = 'COMPLETED';
  stages = {
    pose: { status: 'completed', reason: null, reused: false },
    gestures: { status: 'completed', reason: null, reused: false },
    transcripts: { status: 'completed', reason: null, reused: true },
  };
  await stageDetails.click();
  await expect(pose).toHaveText('Pose · completed');
  await expect(row.getByRole('listitem').filter({ hasText: 'Transcription' })).toContainText('completed (reused)');
  await expect(row.getByText('Check the pose model and video decoding.')).toHaveCount(0);
  expect(starts).toBe(3);
});

test('two uploads run independent automatic analyses', async ({ page, request }) => {
  test.skip(process.env.E2E_REAL_ANALYSIS !== '1', 'Requires a running analysis worker with its ML dependencies.');
  test.setTimeout(600_000);
  const dir = mkdtempSync(join(tmpdir(), 'analysis-e2e-'));
  const fixtures = [
    { name: `silent-vfr-${randomUUID()}.mp4`, color: 'blue', duration: 2, audio: false },
    { name: `speech-${randomUUID()}.mp4`, color: 'green', duration: 4, audio: true },
  ];
  const uploaded: string[] = [];
  const jobIds = new Set<string>();
  const headers: Record<string, string> = {};
  try {
    await page.goto('/');
    await page.getByLabel('Email').fill(process.env.TEST_ADMIN_EMAIL || 'admin@example.com');
    await page.getByLabel('Password').fill(process.env.TEST_ADMIN_PASSWORD || 'test-password-123');
    await page.getByRole('button', { name: 'Sign in', exact: true }).click();
    await expect(page.getByRole('heading', { name: 'Videos', exact: true })).toBeVisible();
    headers.Authorization = `Bearer ${await page.evaluate(() => localStorage.getItem('access_token'))}`;
    for (const fixture of fixtures) {
      const path = join(dir, fixture.name);
      execFileSync('ffmpeg', [
        '-v', 'error', '-f', 'lavfi', '-i', `color=c=${fixture.color}:s=160x90:r=10`,
        ...(fixture.audio ? ['-f', 'lavfi', '-i',
          "flite=text='Hello world. This is a test of video annotation.':voice=slt", '-c:a', 'aac'] : []),
        ...(!fixture.audio ? ['-vf', "select='if(lt(t,1),not(mod(n,3)),1)'", '-fps_mode', 'vfr'] : []),
        '-t', String(fixture.duration), '-c:v', 'libx264', '-pix_fmt', 'yuv420p',
        '-metadata', `comment=${fixture.name}`, '-movflags', '+faststart', path,
      ]);
      await page.locator('input[type="file"]').setInputFiles(path);
      const uploading = page.waitForResponse(response => response.url().endsWith('/api/videos/upload'));
      await page.getByRole('button', { name: 'Upload', exact: true }).click();
      const response = await uploading;
      expect(response.status()).toBe(201);
      uploaded.push((await response.json()).id);
      await expect(page.getByText(`Video "${fixture.name}" uploaded successfully.`)).toBeVisible();
    }
    for (const [index, fixture] of fixtures.entries()) {
      const row = page.getByRole('row').filter({ hasText: fixture.name });
      // Playback readiness and ML completion are independent columns in the administrator's table.
      await expect(row.getByRole('button', { name: 'View', exact: true })).toBeEnabled({ timeout: 120_000 });
      await expect(row.locator('td[headers="automatic-analysis"]')).toContainText(/COMPLETED|FAILED/, { timeout: 300_000 });
      const listed = await request.get('/api/videos', { headers });
      expect(listed.ok()).toBe(true);
      const videos = await listed.json() as { id: string; analysis_job_id: string }[];
      const jobId = videos.find(video => video.id === uploaded[index])?.analysis_job_id;
      expect(jobId).toBeTruthy();
      jobIds.add(jobId!);
      const job = await request.get(`/api/processing/jobs/${jobId}`, { headers });
      expect(job.ok()).toBe(true);
      const detail = await job.json();
      const audioStatus = fixture.audio ? 'completed' : 'skipped';
      await row.getByText('Stage details', { exact: true }).click();
      await expect(row.getByRole('listitem')).toHaveCount(6);
      const speechStage = row.getByRole('listitem').filter({ hasText: 'Transcription' });
      await expect(speechStage).toContainText(audioStatus);
      if (!fixture.audio) await expect(speechStage).toContainText('No audio stream');
      expect(detail).toMatchObject({
        id: jobId, video_id: uploaded[index], job_type: 'multimodal', status: 'COMPLETED',
        result: { processing: { stage_summary: {
          pose: 'completed', gestures: 'completed', facial_expressions: 'completed',
          waveform: audioStatus, audio_features: audioStatus, transcripts: audioStatus,
        } } },
      });
    }
    expect(jobIds.size).toBe(2);
    const exported = await request.get('/api/exports/json', { headers });
    expect(exported.ok()).toBe(true);
    const { videos } = await exported.json();
    for (const [index, fixture] of fixtures.entries()) {
      const video = videos.find((entry: { id: string }) => entry.id === uploaded[index]);
      const analysis = video.automatic_outputs.multimodal;
      expect(analysis.video_id).toBe(uploaded[index]);
      expect(analysis.source_metadata.duration_seconds).toBeCloseTo(fixture.duration, 1);
      expect(analysis.pose.frames.length).toBeGreaterThan(0);
      expect(analysis.facial_expressions.frames.length).toBeGreaterThan(0);
      const timeline = await request.get(`/api/videos/${uploaded[index]}/timeline`, { headers });
      expect(timeline.ok()).toBe(true);
      const { boundaries } = await timeline.json();
      for (const sample of [...analysis.pose.frames, ...analysis.facial_expressions.frames]) {
        expect(sample.timestamp_seconds).toBeCloseTo(boundaries[sample.frame], 5);
      }
      if (!fixture.audio) expect(video.is_vfr).toBe(true);
      if (fixture.audio) {
        expect(analysis.waveform.points.length).toBeGreaterThan(0);
        expect(analysis.audio_features.windows.length).toBeGreaterThan(0);
        const words = analysis.transcripts.segments.map((segment: { text: string }) => segment.text).join(' ');
        expect(words).toMatch(/hello/i);
        expect(words).toMatch(/test/i);
      } else {
        expect(analysis.waveform.status).toBe('skipped');
      }
    }
  } finally {
    try {
      for (const id of uploaded) await deleteTestVideo(request, id, headers);
    } finally {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});
