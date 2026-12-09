import { expect, type APIRequestContext } from '@playwright/test';

export async function deleteTestVideo(request: APIRequestContext, videoId: string, headers: Record<string, string>) {
  // An upload may become editable before the background worker releases its source.
  await expect.poll(async () => {
    const response = await request.delete(`/api/videos/${videoId}`, { headers });
    if (response.status() === 204) return 'deleted';
    const body = await response.json();
    if (response.status() === 409 && body.error === 'Wait for processing to finish before deleting this video') {
      return 'processing';
    }
    throw new Error(`Could not remove test video (${response.status()}): ${body.error || body.detail}`);
  }, { timeout: 120_000, intervals: [500, 1000, 3000] }).toBe('deleted');
}
