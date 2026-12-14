import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { execFileSync } from 'node:child_process';
import { randomUUID } from 'node:crypto';
import { createServer } from 'node:http';
import { mkdtemp, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { mkdir } from 'node:fs/promises';
import { chromium } from 'playwright';

const frontend = fileURLToPath(new URL('../../', import.meta.url));
let browser, server, temporary, base;
const errors = [];

before(
  async () => {
    temporary = await mkdtemp(resolve(tmpdir(), 'bapeten-a11y-'));
    execFileSync(
      process.platform === 'win32' ? 'npm.cmd' : 'npm',
      ['run', 'build', '--', '--outDir', temporary, '--emptyOutDir'],
      { cwd: frontend, stdio: 'pipe', env: { ...process.env, VITE_API_URL: '' } },
    );
    const mime = {
      '.html': 'text/html',
      '.js': 'text/javascript',
      '.css': 'text/css',
      '.png': 'image/png',
      '.woff': 'font/woff',
      '.woff2': 'font/woff2',
    };
    server = createServer(async (request, response) => {
      try {
        const path = decodeURIComponent(new URL(request.url, 'http://localhost').pathname);
        const file = resolve(temporary, '.' + (path === '/' ? '/index.html' : path));
        if (!file.startsWith(temporary + sep)) throw new Error('Invalid path');
        const body = await readFile(file);
        response.writeHead(200, { 'Content-Type': mime[extname(file)] || 'application/octet-stream' });
        response.end(body);
      } catch {
        response.writeHead(404).end();
      }
    });
    await new Promise((resolve) => server.listen(0, '127.0.0.1', resolve));
    base = `http://127.0.0.1:${server.address().port}`;
    browser = await chromium.launch({ headless: true });
  },
  { timeout: 120000 },
);

after(async () => {
  await browser?.close();
  if (server) await new Promise((resolve) => server.close(resolve));
  if (temporary) await rm(temporary, { recursive: true, force: true });
});

async function fixture(width, { result = false, longNames = false } = {}) {
  const context = await browser.newContext({ viewport: { width, height: 900 }, reducedMotion: 'reduce' });
  const aid = randomUUID().replaceAll('-', '');
  const did = randomUUID().replaceAll('-', '');
  if (result) await context.addInitScript((id) => sessionStorage.setItem('bapeten_application_id', id), aid);
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on('pageerror', (error) => errors.push(error.message));
  const filename = (longNames ? 'DokumenSumber'.repeat(25) : 'dokumen-sintetis') + '.png';
  const serial = 'SYN-' + randomUUID();
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/documents'))
      return route.fulfill({
        json: {
          documents: [
            {
              id: 'form',
              category: 'formulir',
              filename: 'form.pdf',
              size: 10,
              sha256: 'form-hash',
              uploaded: 1800000000,
            },
            { id: did, category: 'label', filename, size: 10, sha256: 'source-hash', uploaded: 1800000001 },
          ],
        },
      });
    if (path.endsWith('/jobs/latest'))
      return route.fulfill({
        json: {
          job: { id: 'job', status: 'completed', progress: 100, message: 'Analisis selesai', error: null },
        },
      });
    if (path.endsWith('/results'))
      return route.fulfill({
        json: {
          application_id: aid,
          job_id: 'job',
          source: 'backend',
          result_version: 'test',
          form_reference: {
            facility: 'Fasilitas sintetis',
            address: 'Alamat sintetis',
            personnel: [],
            equipment: [],
          },
          matching_sections: [
            {
              id: 'section',
              category: 'label',
              name: 'Label',
              rows: [
                {
                  id: 'row',
                  field: 'Nomor Seri Unit',
                  expected: serial,
                  observed: serial,
                  score: 100,
                  status: 'MATCH',
                  document_id: did,
                  page: 1,
                  detail: { source_filename: filename },
                },
              ],
            },
          ],
          total_documents: 2,
          analyzed_documents: 1,
          finished_at: 1800000002,
          errors: [],
          warnings: [],
          document_fingerprint: [
            ['form', 'form-hash'],
            [did, 'source-hash'],
          ],
        },
      });
    if (path.endsWith('/preview') || path.endsWith('/file'))
      return route.fulfill({
        contentType: 'image/svg+xml',
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="600" height="800"><title>Dokumen sintetis untuk pengujian</title><rect width="600" height="800" fill="white"/></svg>',
      });
    throw new Error(`Unexpected API request: ${path}`);
  });
  await page.goto(base);
  if (result) await page.locator('.matching-toolbar').waitFor();
  return { context, page };
}

async function assertNoPageOverflow(page) {
  const sizes = await page.evaluate(() => ({
    viewport: innerWidth,
    document: document.documentElement.scrollWidth,
  }));
  assert.ok(sizes.document <= sizes.viewport + 1, JSON.stringify(sizes));
}

async function assertModalOwnsFocus(page, selector) {
  for (const key of ['Tab', 'Tab', 'Tab', 'Shift+Tab', 'Shift+Tab']) {
    await page.keyboard.press(key);
    const focus = await page.evaluate(
      (selector) => ({
        modal: document.querySelector(selector)?.matches(':modal'),
        contained: document.querySelector(selector)?.contains(document.activeElement),
        body: document.activeElement === document.body,
      }),
      selector,
    );
    assert.ok(focus.modal && (focus.contained || focus.body), JSON.stringify(focus));
  }
}

async function screenshot(page, name) {
  const directory = resolve(frontend, '../logs/checks/accessibility');
  await mkdir(directory, { recursive: true });
  await page.screenshot({ path: resolve(directory, name + '.png') });
}

test('detail modal supports keyboard, focus restoration, nested source, backdrop, and contrast', async () => {
  const { context, page } = await fixture(1280, { result: true, longNames: true });
  try {
    const trigger = page.getByRole('button', { name: 'Lihat detail Nomor Seri Unit', exact: true });
    await trigger.focus();
    await page.keyboard.press('Enter');
    const modal = page.getByRole('dialog', { name: 'Detail matching', exact: true });
    await modal.waitFor();
    const closeSize = await modal.getByRole('button', { name: 'Tutup detail', exact: true }).boundingBox();
    assert.ok(closeSize.width >= 44 && closeSize.height >= 44);
    assert.equal(
      await modal.locator('[aria-label="Tutup detail"]').evaluate((el) => el === document.activeElement),
      true,
    );
    await assertModalOwnsFocus(page, '.detail-panel');
    const colors = await page.locator('.detail-origin').evaluate((el) => ({
      text: getComputedStyle(el).color,
      background: getComputedStyle(el.closest('dialog')).backgroundColor,
    }));
    function luminance(rgb) {
      const c = rgb
        .match(/\d+/g)
        .slice(0, 3)
        .map(Number)
        .map((v) => v / 255)
        .map((v) => (v <= 0.04045 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4));
      return c[0] * 0.2126 + c[1] * 0.7152 + c[2] * 0.0722;
    }
    const light = Math.max(luminance(colors.text), luminance(colors.background));
    const dark = Math.min(luminance(colors.text), luminance(colors.background));
    assert.ok((light + 0.05) / (dark + 0.05) >= 4.5, JSON.stringify(colors));
    await screenshot(page, 'detail-desktop');
    await modal.getByRole('button', { name: 'Lihat dokumen sumber' }).click();
    const source = page.locator('.source-viewer');
    await source.waitFor();
    await source.getByRole('button', { name: 'Tutup dokumen sumber', exact: true }).focus();
    await page.keyboard.press('Escape');
    await source.waitFor({ state: 'hidden' });
    assert.equal(await modal.isVisible(), true);
    assert.equal(
      await modal
        .getByRole('button', { name: 'Lihat dokumen sumber' })
        .evaluate((el) => el === document.activeElement),
      true,
    );
    await page.keyboard.press('Escape');
    await modal.waitFor({ state: 'hidden' });
    assert.equal(await trigger.evaluate((el) => el === document.activeElement), true);
    assert.equal(await page.evaluate(() => document.body.style.overflow), '');
    await trigger.click();
    await modal.waitFor();
    await page.mouse.click(10, 200);
    await modal.waitFor({ state: 'hidden' });
    assert.equal(await trigger.evaluate((el) => el === document.activeElement), true);
  } finally {
    await context.close();
  }
});

test('closed mobile menu is excluded from keyboard navigation; opening and closing restores focus', async () => {
  const { context, page } = await fixture(390);
  try {
    const menu = page.getByRole('button', { name: 'Buka menu', exact: true });
    assert.equal(await page.getByRole('navigation', { name: 'Navigasi utama' }).count(), 0);
    for (let i = 0; i < 12; i++) {
      await page.keyboard.press('Tab');
      assert.equal(await page.evaluate(() => !!document.activeElement?.closest('.sidebar')), false);
    }
    for (const method of ['escape', 'close', 'backdrop', 'navigate']) {
      await page.emulateMedia({ reducedMotion: method === 'navigate' ? 'no-preference' : 'reduce' });
      await menu.focus();
      await page.keyboard.press('Enter');
      const drawer = page.getByRole('dialog', { name: 'Menu navigasi', exact: true });
      await drawer.waitFor();
      assert.equal(
        await drawer
          .getByRole('button', { name: 'Tutup menu', exact: true })
          .evaluate((el) => getComputedStyle(el).color),
        'rgb(255, 255, 255)',
      );
      assert.equal(
        await drawer.evaluate((el) => getComputedStyle(el).transitionDuration),
        method === 'navigate' ? '0.2s' : '0s',
      );
      assert.equal(await menu.getAttribute('aria-expanded'), 'true');
      await assertModalOwnsFocus(page, 'dialog.sidebar');
      if (method === 'escape') await screenshot(page, 'menu-mobile');
      if (method === 'escape') await page.keyboard.press('Escape');
      if (method === 'close') await drawer.getByRole('button', { name: 'Tutup menu', exact: true }).click();
      if (method === 'backdrop') await page.mouse.click(385, 400);
      if (method === 'navigate')
        await drawer.getByRole('button', { name: 'Upload Dokumen', exact: true }).click();
      await drawer.waitFor({ state: 'hidden' });
      assert.equal(await menu.getAttribute('aria-expanded'), 'false');
      assert.equal(await menu.evaluate((el) => el === document.activeElement), true);
      assert.equal(await page.evaluate(() => document.body.style.overflow), '');
    }
    await menu.click();
    await page.setViewportSize({ width: 1280, height: 900 });
    await page.waitForFunction(() => !!document.querySelector('aside.sidebar'));
    assert.equal(await page.evaluate(() => document.querySelectorAll(':modal').length), 0);
    assert.equal(await page.evaluate(() => document.body.style.overflow), '');
    assert.equal(await page.getByRole('navigation', { name: 'Navigasi utama' }).isVisible(), true);
    await page.setViewportSize({ width: 390, height: 900 });
    await page.waitForFunction(() => !!document.querySelector('dialog.sidebar:not([open])'));
    assert.equal(await menu.getAttribute('aria-expanded'), 'false');
  } finally {
    await context.close();
  }
});

test('all five pages fit narrow screens and intermediate widths with synthetic document names', async () => {
  for (const width of [320, 390, 720, 721, 1000, 1280]) {
    for (const result of [false, true]) {
      const { context, page } = await fixture(width, { result, longNames: true });
      try {
        for (const name of [
          'Dashboard',
          'Upload Dokumen',
          'Formulir Permohonan',
          'Hasil Matching',
          'Dokumen',
        ]) {
          if (width <= 720) await page.getByRole('button', { name: 'Buka menu', exact: true }).click();
          await page
            .getByRole('navigation', { name: 'Navigasi utama' })
            .getByRole('button', { name, exact: true })
            .click();
          await assertNoPageOverflow(page);
        }
        if (width === 320 && result) {
          await page.getByRole('button', { name: 'Buka menu', exact: true }).click();
          await page.getByRole('button', { name: 'Hasil Matching', exact: true }).click();
          const trigger = page.getByRole('button', { name: 'Lihat detail Nomor Seri Unit', exact: true });
          await trigger.click();
          await page.locator('.detail-panel').waitFor();
          await assertNoPageOverflow(page);
          const size = await page
            .locator('.detail-panel')
            .evaluate((el) => ({ client: el.clientWidth, scroll: el.scrollWidth }));
          assert.ok(size.scroll <= size.client + 1, JSON.stringify(size));
          await screenshot(page, 'detail-320');
          await page.keyboard.press('Escape');
        }
      } finally {
        await context.close();
      }
    }
  }
});

test('200 percent layout zoom keeps pages and modal controls within the viewport', async () => {
  const { context, page } = await fixture(640, { result: true, longNames: true });
  try {
    await page.evaluate(() => {
      document.documentElement.style.zoom = '2';
    });
    for (const name of ['Dashboard', 'Upload Dokumen', 'Formulir Permohonan', 'Hasil Matching', 'Dokumen']) {
      await page.getByRole('button', { name: 'Buka menu', exact: true }).click();
      await page
        .getByRole('navigation', { name: 'Navigasi utama' })
        .getByRole('button', { name, exact: true })
        .click();
      await assertNoPageOverflow(page);
    }
    await page.getByRole('button', { name: 'Buka menu', exact: true }).click();
    await page.getByRole('button', { name: 'Hasil Matching', exact: true }).click();
    await page.getByRole('button', { name: 'Lihat detail Nomor Seri Unit', exact: true }).click();
    await page.locator('.detail-panel').waitFor();
    await assertNoPageOverflow(page);
    await screenshot(page, 'detail-zoom-200');
    await page.getByRole('button', { name: 'Tutup detail', exact: true }).click();
    assert.equal(await page.locator('.detail-panel').count(), 0);
  } finally {
    await context.close();
  }
});

test('browser has no runtime errors', () => assert.deepEqual(errors, []));
