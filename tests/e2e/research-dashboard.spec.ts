import { expect, test } from '@playwright/test';

test('research report filters also scope CSV and JSON downloads', async ({ page }) => {
  const videoId = 'c0d0755c-6516-4895-8f83-bc027da79482';
  const annotatorId = 'e56cfcc6-6b9b-4139-b9d8-189cff2d40a6';
  const token = 'research-dashboard-test';
  const downloadQueries: Record<string, Record<string, string>> = {};
  const reportQueries: Record<string, string>[] = [];

  await page.addInitScript(value => localStorage.setItem('access_token', value), token);
  await page.route('**/api/auth/me', route => route.fulfill({ json: { role: 'administrator' } }));
  await page.route('**/api/videos', route => route.fulfill({ json: [] }));
  await page.route('**/api/exports/options', route => route.fulfill({ json: {
    videos: [{ id: videoId, name: 'Shared interview.mp4' }],
    annotators: [{ id: annotatorId, name: 'Casey' }],
  } }));
  await page.route(/\/api\/exports\/agreement(?:\?|$)/, route => {
    const query = Object.fromEntries(new URL(route.request().url()).searchParams);
    reportQueries.push(query);
    if (query.status === 'returned') {
      return route.fulfill({ status: 503, json: { detail: 'Research report temporarily unavailable.' } });
    }
    return route.fulfill({ json: {
      revision: 'submitted', protocol_group: 'shared', pair_summaries: [],
      videos: query.status === 'approved' ? [{
        video_id: videoId, source_filename: 'Shared interview.mp4', protocol_group: 'shared',
        contributors: [{ annotator_id: annotatorId, annotator_name: 'Casey', annotation_round: 1,
          submission_version: 1, status: 'approved', segment_count: 2 }],
        comparisons: [],
      }] : [],
    } });
  });
  await page.route(/\/api\/exports\/(csv|json)(?:\?|$)/, route => {
    expect(route.request().headers().authorization).toBe(`Bearer ${token}`);
    const url = new URL(route.request().url());
    const format = url.pathname.endsWith('/csv') ? 'csv' : 'json';
    downloadQueries[format] = Object.fromEntries(url.searchParams);
    return route.fulfill({
      contentType: format === 'csv' ? 'text/csv' : 'application/json',
      headers: { 'Content-Disposition': `attachment; filename="annotations.${format}"` },
      body: format === 'csv' ? 'video_id\n' : '{"videos":[]}',
    });
  });

  await page.goto('/');
  await page.getByRole('button', { name: 'Research reports', exact: true }).click();
  await expect(page.getByRole('heading', { name: 'Research reports', exact: true })).toBeVisible();
  const protocol = page.getByLabel('Protocol group', { exact: true });
  const status = page.getByLabel('Status', { exact: true });
  await expect(protocol).toHaveValue('shared');
  await protocol.selectOption('');
  await expect.poll(() => reportQueries.at(-1)).toEqual({});
  await protocol.selectOption('shared');
  await page.getByLabel('Video', { exact: true }).selectOption(videoId);
  await page.getByLabel('Annotator', { exact: true }).selectOption(annotatorId);
  await status.selectOption('approved');
  const filters = { video_id: videoId, annotator_id: annotatorId, protocol_group: 'shared', status: 'approved' };
  await expect.poll(() => reportQueries.at(-1)).toEqual(filters);
  await expect(page.getByRole('heading', { name: 'Shared interview.mp4' })).toBeVisible();
  await expect(page.getByRole('row', { name: /Casey/ })).toContainText('Approved');

  for (const format of ['csv', 'json']) {
    const download = page.waitForEvent('download');
    await page.getByRole('button', { name: `Download ${format.toUpperCase()}`, exact: true }).click();
    expect((await download).suggestedFilename()).toBe(`annotations.${format}`);
    expect(downloadQueries[format]).toEqual({ ...filters, revision: 'submitted' });
  }
  await status.selectOption('returned');
  await expect(page.getByRole('alert')).toContainText('Research report temporarily unavailable.');
  await status.selectOption('');
  await expect(page.getByRole('alert')).toHaveCount(0);
  await expect(page.getByText('No shared videos match these filters.')).toBeVisible();
});
