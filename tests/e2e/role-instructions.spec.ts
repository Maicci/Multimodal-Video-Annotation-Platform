import { expect, test } from '@playwright/test';

test('administrators publish separate plain-text instructions to each dashboard', async ({ page }) => {
  // Isolate the browser exercise from any instructions already published on the test stack.
  const records = new Map([
    ['annotator', { text: '', version: 0 }],
    ['reviewer', { text: 'Previous review instructions', version: 2 }],
  ]);
  let role = 'administrator';
  let failRead = true;
  const token = 'instructions-dashboard-test';
  await page.addInitScript(value => localStorage.setItem('access_token', value), token);
  await page.route('**/api/auth/me', route => route.fulfill({ json: { role } }));
  for (const resource of ['videos', 'me/assignments', 'reviews']) {
    await page.route(`**/api/${resource}`, route => route.fulfill({ json: [] }));
  }
  await page.route('**/api/instructions/*', route => {
    const request = route.request();
    expect(request.headers().authorization).toBe(`Bearer ${token}`);
    const audience = request.url().split('/').pop()!;
    expect(role === 'administrator' || role === audience).toBe(true);
    const record = records.get(audience)!;
    if (request.method() === 'PUT') {
      expect(role).toBe('administrator');
      const { text, version } = request.postDataJSON();
      if (version !== record.version) {
        return route.fulfill({ status: 409, json: { detail: 'Instructions changed in another session.' } });
      }
      record.text = text;
      record.version++;
    } else if (role === 'annotator' && failRead) {
      return route.fulfill({ status: 503, json: { detail: 'Instructions unavailable.' } });
    }
    return route.fulfill({ json: record });
  });

  await page.setViewportSize({ width: 390, height: 720 });
  await page.goto('/');
  const open = page.getByRole('button', { name: 'Instructions', exact: true });
  await open.press('Enter');
  const dialog = page.getByRole('dialog', { name: 'Study instructions' });
  await expect(dialog.getByText('No instructions posted')).toBeVisible();
  const annotation = dialog.getByRole('textbox', { name: 'Annotation instructions' });
  const review = dialog.getByRole('textbox', { name: 'Review instructions' });
  await expect(review).toHaveValue('Previous review instructions');
  const annotationText = 'Describe each sound.\n<em>Include quiet intervals.</em>';
  const reviewText = 'Check that both descriptions cover the selected interval.';
  await annotation.fill(annotationText);
  await dialog.getByRole('button', { name: 'Save annotator instructions' }).click();
  await expect(dialog.getByText('Published')).toHaveCount(2);
  expect(records.get('annotator')).toEqual({ text: annotationText, version: 1 });
  await review.fill(reviewText);
  records.set('reviewer', { text: 'Changed by another administrator', version: 3 });
  await dialog.getByRole('button', { name: 'Save reviewer instructions' }).click();
  await expect(dialog.getByRole('alert')).toContainText('Instructions changed in another session.');
  await expect(review).toHaveValue(reviewText);
  page.once('dialog', prompt => prompt.accept());
  await dialog.getByRole('button', { name: 'Reload instructions' }).click();
  await expect(review).toHaveValue('Changed by another administrator');
  await review.fill(reviewText);
  await dialog.getByRole('button', { name: 'Save reviewer instructions' }).click();
  await expect(dialog.getByText('Published')).toHaveCount(2);
  expect(await dialog.evaluate(element => element.scrollWidth <= element.clientWidth)).toBe(true);
  await page.keyboard.press('Escape');
  await expect(open).toBeFocused();

  role = 'annotator';
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('Instructions unavailable.');
  failRead = false;
  await page.getByRole('button', { name: 'Reload instructions' }).click();
  await expect(page.getByText(annotationText)).toBeVisible();
  await expect(page.locator('em')).toHaveCount(0);
  await expect(page.getByText(reviewText)).toHaveCount(0);
  await expect(page.getByRole('textbox')).toHaveCount(0);
  role = 'reviewer';
  await page.reload();
  await expect(page.getByText(reviewText)).toBeVisible();
  await expect(page.getByText(annotationText)).toHaveCount(0);
  await expect(page.getByRole('textbox')).toHaveCount(0);
});
