import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { randomBytes, randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { createServer } from 'vite';
import { chromium } from 'playwright';

let server, browser, base;
const errors = [];
before(async () => {
  server = await createServer({
    root: fileURLToPath(new URL('../../', import.meta.url)),
    server: { host: '127.0.0.1', port: 0, strictPort: false },
  });
  await server.listen();
  base = server.resolvedUrls.local[0];
  browser = await chromium.launch();
});
after(async () => {
  await browser?.close();
  await server?.close();
});

async function fixture({ insecure = false, result = false, search } = {}) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const aid = randomUUID();
  if (insecure) await context.addInitScript(() => Object.defineProperty(window, 'crypto', { value: {} }));
  if (result) await context.addInitScript((id) => sessionStorage.setItem('bapeten_application_id', id), aid);
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/classify'))
      return route.fulfill({
        json: { category: 'label', layer: 2, confidence: 1, reason: 'Synthetic classification' },
      });
    if (path.endsWith('/documents'))
      return route.fulfill({
        json: {
          documents: [
            {
              id: 'doc',
              category: 'label',
              filename: 'source.pdf',
              size: 64,
              sha256: 'source-hash',
              uploaded: 1,
            },
          ],
        },
      });
    if (path.endsWith('/jobs/latest'))
      return route.fulfill({ json: { job: { id: 'job', status: 'completed', progress: 100 } } });
    if (path.endsWith('/results'))
      return route.fulfill({
        json: {
          application_id: aid,
          job_id: 'job',
          form_reference: { facility: 'Synthetic', address: 'Synthetic', personnel: [], equipment: [] },
          matching_sections: [
            {
              id: 'section',
              category: 'label',
              name: 'Label',
              rows: [
                {
                  id: 'row',
                  field: 'Nomor Seri Unit',
                  expected: 'ABC',
                  observed: 'ABC',
                  score: 100,
                  status: 'MATCH',
                  document_id: 'doc',
                  page: 1,
                },
              ],
            },
          ],
          errors: [],
          warnings: [],
          total_documents: 1,
          analyzed_documents: 1,
          finished_at: 1,
          document_fingerprint: [['doc', 'source-hash']],
        },
      });
    if (path.endsWith('/preview'))
      return route.fulfill({
        contentType: 'image/svg+xml',
        body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',
      });
    if (path.endsWith('/search') && search) return search(route);
    throw new Error('Unexpected API request: ' + path);
  });
  await page.goto(base);
  return { context, page };
}

test('batch intake keeps different content, deduplicates equal content, and serializes rapid selections', async () => {
  for (const insecure of [false, true]) {
    const { context, page } = await fixture({ insecure });
    try {
      await page
        .getByRole('navigation', { name: 'Navigasi utama' })
        .getByRole('button', { name: 'Upload Dokumen', exact: true })
        .click();
      const first = randomBytes(64);
      const second = Buffer.from(first);
      second[63] ^= 1;
      const input = page.locator('#upload input[type="file"]').first();
      await input.setInputFiles([
        { name: 'label.bmp', mimeType: 'image/bmp', buffer: first },
        { name: 'label.bmp', mimeType: 'image/bmp', buffer: second },
        { name: 'renamed.bmp', mimeType: 'image/bmp', buffer: first },
      ]);
      await page.getByRole('button', { name: 'Hapus label.bmp', exact: true }).first().waitFor();
      assert.equal(await page.getByRole('button', { name: 'Hapus label.bmp', exact: true }).count(), 2);
      assert.equal(await page.getByRole('button', { name: 'Hapus renamed.bmp', exact: true }).count(), 0);
      await page.evaluate(async () => {
        const input = document.querySelector('#upload input[type="file"]');
        for (let n = 0; n < 2; n++) {
          const transfer = new DataTransfer();
          transfer.items.add(new File(['same-content-new-selection'], 'rapid.bmp', { type: 'image/bmp' }));
          input.files = transfer.files;
          input.dispatchEvent(new Event('change', { bubbles: true }));
        }
      });
      await page.getByRole('button', { name: 'Hapus rapid.bmp', exact: true }).waitFor();
      await page.getByText(/1 berkas dengan isi yang sama sudah ada/).waitFor();
      assert.equal(await page.getByRole('button', { name: 'Hapus rapid.bmp', exact: true }).count(), 1);
    } finally {
      await context.close();
    }
  }
});

test('manual intake uses content identity and clearing cancels a pending read', async () => {
  const { context, page } = await fixture();
  try {
    await page
      .getByRole('navigation', { name: 'Navigasi utama' })
      .getByRole('button', { name: 'Upload Dokumen', exact: true })
      .click();
    await page.getByRole('button', { name: 'Tambah ke Kategori', exact: true }).click();
    const manual = page.getByRole('dialog', { name: 'Tambah ke Kategori', exact: true });
    await manual.getByRole('combobox').selectOption('label');
    const bytes = randomBytes(64);
    const other = Buffer.from(bytes);
    other[0] ^= 1;
    await manual.locator('input[type="file"]').setInputFiles([
      { name: 'manual.bmp', mimeType: 'image/bmp', buffer: bytes },
      { name: 'manual.bmp', mimeType: 'image/bmp', buffer: other },
    ]);
    await page.getByRole('button', { name: 'Hapus manual.bmp', exact: true }).first().waitFor();
    assert.equal(await page.getByRole('button', { name: 'Hapus manual.bmp', exact: true }).count(), 2);
    await page.evaluate(() => {
      const read = File.prototype.arrayBuffer;
      File.prototype.arrayBuffer = async function () {
        if (this.name === 'delayed.bmp')
          await new Promise((resolve) => {
            window.releaseFileRead = resolve;
          });
        return read.call(this);
      };
    });
    await page
      .locator('#upload input[type="file"]')
      .first()
      .setInputFiles({ name: 'delayed.bmp', mimeType: 'image/bmp', buffer: randomBytes(65) });
    await page.waitForFunction(() => typeof window.releaseFileRead === 'function');
    assert.equal(await page.getByRole('button', { name: 'Mulai Analisis', exact: true }).isDisabled(), true);
    page.once('dialog', (dialog) => dialog.accept());
    await page.getByRole('button', { name: 'Kosongkan', exact: true }).click();
    await page.evaluate(() => window.releaseFileRead());
    await page.getByText('Sedang memeriksa isi berkas. Tunggu hingga selesai.').waitFor({ state: 'hidden' });
    assert.equal(await page.getByRole('button', { name: 'Hapus delayed.bmp', exact: true }).count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Hapus manual.bmp', exact: true }).count(), 0);
  } finally {
    await context.close();
  }
});

test('search ignores delayed responses after editing, closing, or replacing the query and recovers from errors', async () => {
  const routes = new Map();
  const waiters = new Map();
  const receive = (query) =>
    new Promise((resolve) => {
      if (routes.has(query)) resolve(routes.get(query));
      else waiters.set(query, resolve);
    });
  const { context, page } = await fixture({
    result: true,
    search: (route) => {
      const query = new URL(route.request().url()).searchParams.get('q');
      routes.set(query, route);
      waiters.get(query)?.(route);
    },
  });
  try {
    // Keep transport running to exercise stale-response guards independently of abort support.
    await page.evaluate(() => {
      const fetch = window.fetch;
      window.fetch = (input, options) =>
        fetch(input, String(input).includes('/search?') ? { ...options, signal: undefined } : options);
    });
    await page.getByRole('button', { name: 'Lihat detail Nomor Seri Unit', exact: true }).click();
    await page.getByRole('button', { name: 'Lihat dokumen sumber', exact: true }).click();
    await page.keyboard.press('Control+f');
    const input = page.getByRole('searchbox', { name: 'Cari teks dalam dokumen sumber' });
    const firstQuery = randomUUID();
    const secondQuery = randomUUID();
    await input.fill(firstQuery);
    await input.press('Enter');
    const first = await receive(firstQuery);
    await input.fill(secondQuery);
    await input.press('Enter');
    const second = await receive(secondQuery);
    await second.fulfill({
      json: {
        matches: [
          { page: 2, snippet: secondQuery },
          { page: 3, snippet: secondQuery },
        ],
      },
    });
    await page.getByRole('status').filter({ hasText: '1/2 · Hal. 2' }).waitFor();
    await first.fulfill({ json: { matches: [{ page: 9, snippet: firstQuery }] } });
    await page.waitForFunction(
      () => document.querySelector('.source-viewer-search button[type="submit"]')?.disabled === false,
    );
    assert.equal(await input.inputValue(), secondQuery);
    assert.equal(await page.locator('.source-viewer-search-status').innerText(), '1/2 · Hal. 2');
    await page.getByRole('button', { name: 'Hasil berikutnya', exact: true }).click();
    assert.equal(await page.locator('.source-viewer-search-status').innerText(), '2/2 · Hal. 3');
    const closingQuery = randomUUID();
    await input.fill(closingQuery);
    await input.press('Enter');
    const closing = await receive(closingQuery);
    await page.getByRole('button', { name: 'Tutup pencarian', exact: true }).click();
    await closing.fulfill({ json: { matches: [{ page: 8, snippet: closingQuery }] } });
    await page.getByRole('button', { name: 'Cari (Ctrl+F)', exact: true }).click();
    assert.equal(await input.inputValue(), '');
    assert.equal(await page.locator('.source-viewer-search-status').count(), 0);
    const failedQuery = randomUUID();
    await input.fill(failedQuery);
    await input.press('Enter');
    const failed = await receive(failedQuery);
    await failed.fulfill({ status: 503, json: { detail: 'Synthetic failure' } });
    await page.getByRole('alert').filter({ hasText: 'Pencarian gagal. Coba kembali.' }).waitFor();
    await input.fill('NO-MATCH-' + randomUUID());
    const retryQuery = await input.inputValue();
    await input.press('Enter');
    const retry = await receive(retryQuery);
    await retry.fulfill({ json: { matches: [] } });
    await page.getByRole('status').filter({ hasText: 'Tidak ditemukan' }).waitFor();
    assert.equal(await page.getByRole('alert').filter({ hasText: 'Pencarian gagal' }).count(), 0);
  } finally {
    await context.close();
  }
});

test('document flows have no uncaught browser errors', () => assert.deepEqual(errors, []));
