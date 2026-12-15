import assert from 'node:assert/strict';
import { after, before, test } from 'node:test';
import { randomBytes, randomUUID } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { mkdir } from 'node:fs/promises';
import { resolve } from 'node:path';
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

async function fixture({ insecure = false, result = false, search, classify } = {}) {
  const context = await browser.newContext({ viewport: { width: 1280, height: 900 } });
  const aid = randomUUID();
  if (insecure) await context.addInitScript(() => Object.defineProperty(window, 'crypto', { value: {} }));
  if (result) await context.addInitScript((id) => sessionStorage.setItem('bapeten_application_id', id), aid);
  const page = await context.newPage();
  page.setDefaultTimeout(10000);
  page.on('pageerror', (error) => errors.push(error.message));
  await page.route('**/api/v1/**', async (route) => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/classify') && classify) return classify(route);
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
      window.fileReads = [];
      File.prototype.arrayBuffer = async function () {
        window.fileReads.push(this.name);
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
      .setInputFiles([
        { name: 'delayed.bmp', mimeType: 'image/bmp', buffer: randomBytes(65) },
        { name: 'cancelled.bmp', mimeType: 'image/bmp', buffer: randomBytes(66) },
      ]);
    await page.waitForFunction(() => typeof window.releaseFileRead === 'function');
    assert.equal(await page.getByRole('button', { name: 'Mulai Analisis', exact: true }).isDisabled(), true);
    page.once('dialog', (dialog) => dialog.accept());
    await page.getByRole('button', { name: 'Kosongkan', exact: true }).click();
    await page.evaluate(() => window.releaseFileRead());
    await page.getByText('Sedang memeriksa isi berkas. Tunggu hingga selesai.').waitFor({ state: 'hidden' });
    assert.equal(await page.getByRole('button', { name: 'Hapus delayed.bmp', exact: true }).count(), 0);
    assert.equal(await page.getByRole('button', { name: 'Hapus manual.bmp', exact: true }).count(), 0);
    assert.deepEqual(await page.evaluate(() => window.fileReads), ['delayed.bmp']);
  } finally {
    await context.close();
  }
});

async function recordClassifications(page, ignoreAbort = false) {
  await page.evaluate((ignoreAbort) => {
    const fetch = window.fetch;
    window.classifications = [];
    window.fetch = (input, options) => {
      if (String(input).endsWith('/classify')) {
        window.classifications.push({ filename: options.body.get('file').name, signal: options.signal });
        if (ignoreAbort) return fetch(input, { ...options, signal: undefined });
      }
      return fetch(input, options);
    };
  }, ignoreAbort);
}

async function classificationSnapshot(page) {
  await page.evaluate(
    () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
  );
  return page.evaluate(() =>
    window.classifications.map(({ filename, signal }) => ({ filename, aborted: signal.aborted })),
  );
}

test(
  'clearing cancels active classification requests and a new batch still completes',
  { timeout: 30000 },
  async () => {
    const requests = [];
    const { context, page } = await fixture({
      classify: (route) => {
        requests.push(route);
      },
    });
    try {
      await recordClassifications(page);
      await page
        .getByRole('navigation', { name: 'Navigasi utama' })
        .getByRole('button', { name: 'Upload Dokumen', exact: true })
        .click();
      const input = page.locator('#upload input[type="file"]').first();
      const prefix = randomUUID();
      await input.setInputFiles(
        Array.from({ length: 5 }, (_, index) => ({
          name: `${prefix}-${index}.bmp`,
          mimeType: 'image/bmp',
          buffer: randomBytes(64 + index),
        })),
      );
      await page.waitForFunction(() => window.classifications.length === 2);
      page.once('dialog', (dialog) => dialog.accept());
      await page.getByRole('button', { name: 'Kosongkan', exact: true }).click();
      await page.waitForFunction(() => window.classifications.every(({ signal }) => signal.aborted));
      const fresh = randomUUID() + '.bmp';
      const response = page.waitForRequest(
        (request) => request.url().endsWith('/classify') && request.postData()?.includes(fresh),
      );
      await input.setInputFiles({ name: fresh, mimeType: 'image/bmp', buffer: randomBytes(80) });
      await response;
      await page.waitForFunction(() => window.classifications.length === 3);
      await requests[2].fulfill({
        json: { category: 'label', layer: 2, confidence: 1, reason: 'Verified new batch' },
      });
      await page.getByText('Mengenali 1 dokumen…', { exact: true }).waitFor({ state: 'hidden' });
      assert.deepEqual(await classificationSnapshot(page), [
        { filename: `${prefix}-0.bmp`, aborted: true },
        { filename: `${prefix}-1.bmp`, aborted: true },
        { filename: fresh, aborted: false },
      ]);
      assert.equal(await page.locator('#upload .delete-icon').count(), 1);
      assert.equal(await page.getByRole('button', { name: `Hapus ${fresh}`, exact: true }).count(), 1);
      assert.match(
        await page.locator('#upload .table-category-select').first().innerText(),
        /Label Unit dan Tabung/,
      );
    } finally {
      await context.close();
    }
  },
);

test(
  'late classification responses cannot restart a cleared or reset batch',
  { timeout: 45000 },
  async () => {
    for (const action of ['clear', 'reset']) {
      const requests = [];
      const { context, page } = await fixture({
        classify: (route) => {
          requests.push(route);
        },
      });
      try {
        await recordClassifications(page, true);
        const nav = page.getByRole('navigation', { name: 'Navigasi utama' });
        await nav.getByRole('button', { name: 'Upload Dokumen', exact: true }).click();
        const prefix = randomUUID();
        const input = page.locator('#upload input[type="file"]').first();
        await input.setInputFiles(
          Array.from({ length: 4 }, (_, index) => ({
            name: `${prefix}-${index}.bmp`,
            mimeType: 'image/bmp',
            buffer: randomBytes(91 + index),
          })),
        );
        await page.waitForFunction(() => window.classifications.length === 2);
        if (action === 'clear') {
          page.once('dialog', (dialog) => dialog.accept());
          await page.getByRole('button', { name: 'Kosongkan', exact: true }).click();
        } else {
          await nav.getByRole('button', { name: 'Dashboard', exact: true }).click();
          await page.getByRole('button', { name: 'Mulai Evaluasi Baru', exact: true }).click();
          await page
            .getByRole('dialog', { name: 'Mulai evaluasi baru?', exact: true })
            .getByRole('button', { name: 'Mulai Evaluasi Baru', exact: true })
            .click();
        }
        const fresh = randomUUID() + '.bmp';
        const sent = page.waitForRequest(
          (request) => request.url().endsWith('/classify') && request.postData()?.includes(fresh),
        );
        await input.setInputFiles({ name: fresh, mimeType: 'image/bmp', buffer: randomBytes(120) });
        await sent;
        await page.waitForFunction(() => window.classifications.length === 3);
        await requests[2].fulfill({
          json: { category: 'label', layer: 2, confidence: 1, reason: 'New batch' },
        });
        await requests[0].fulfill({
          json: { category: 'proteksi', layer: 2, confidence: 1, reason: 'Late old batch' },
        });
        await requests[1].fulfill({
          json: { category: 'unknown', layer: 0, confidence: 0, reason: 'Late old failure' },
        });
        const snapshot = await classificationSnapshot(page);
        assert.equal(snapshot.length, 3);
        assert.equal(
          snapshot.slice(0, 2).every((item) => item.aborted),
          true,
        );
        assert.equal(await page.locator('#upload .delete-icon').count(), 1);
        assert.match(
          await page.locator('#upload .table-category-select').first().innerText(),
          /Label Unit dan Tabung/,
        );
      } finally {
        await context.close();
      }
    }
  },
);

test(
  'dismissing clear preserves work; removed queued items are skipped and server failures still require review',
  { timeout: 30000 },
  async () => {
    const requests = [];
    const { context, page } = await fixture({
      classify: (route) => {
        requests.push(route);
      },
    });
    try {
      await recordClassifications(page);
      await page
        .getByRole('navigation', { name: 'Navigasi utama' })
        .getByRole('button', { name: 'Upload Dokumen', exact: true })
        .click();
      const names = Array.from({ length: 4 }, () => randomUUID() + '.bmp');
      await page
        .locator('#upload input[type="file"]')
        .first()
        .setInputFiles(
          names.map((name, index) => ({ name, mimeType: 'image/bmp', buffer: randomBytes(141 + index) })),
        );
      await page.waitForFunction(() => window.classifications.length === 2);
      page.once('dialog', (dialog) => dialog.dismiss());
      await page.getByRole('button', { name: 'Kosongkan', exact: true }).click();
      assert.equal(
        (await classificationSnapshot(page)).every((item) => !item.aborted),
        true,
      );
      await page.getByRole('button', { name: `Hapus ${names[2]}`, exact: true }).click();
      const sent = page.waitForRequest(
        (request) => request.url().endsWith('/classify') && request.postData()?.includes(names[3]),
      );
      await requests[0].fulfill({
        json: {
          category: 'label',
          layer: 2,
          confidence: 1,
          extra_categories: [{ category: 'fungsi' }],
          reason: 'Verified content',
        },
      });
      await sent;
      await requests[1].fulfill({ status: 503, json: { detail: 'Synthetic classification failure' } });
      await requests[2].fulfill({
        json: { category: 'paparan', layer: 2, confidence: 1, reason: 'Verified content' },
      });
      await page.waitForFunction(() => !document.querySelector('#upload .tiny-counter'));
      const snapshot = await classificationSnapshot(page);
      assert.deepEqual(
        snapshot.map((item) => item.filename),
        [names[0], names[1], names[3]],
      );
      assert.equal(
        snapshot.every((item) => !item.aborted),
        true,
      );
      assert.equal(await page.locator('#upload .delete-icon').count(), 3);
      const rows = page.locator('#upload tbody tr');
      assert.match(await rows.filter({ hasText: names[0] }).innerText(), /Label Unit dan Tabung/);
      assert.match(await rows.filter({ hasText: names[0] }).innerText(), /Uji Fungsi/);
      assert.match(await rows.filter({ hasText: names[1] }).innerText(), /Perlu Pilih Kategori/);
      assert.match(await rows.filter({ hasText: names[3] }).innerText(), /Paparan/);
    } finally {
      await context.close();
    }
  },
);

test(
  'classification timeout still aborts transport and leaves the file available for manual categorization',
  { timeout: 30000 },
  async () => {
    const { context, page } = await fixture({ classify: () => {} });
    try {
      await recordClassifications(page);
      await page.evaluate(() => {
        const schedule = window.setTimeout;
        window.setTimeout = (callback, delay, ...args) =>
          schedule(callback, delay === 90000 ? 0 : delay, ...args);
      });
      await page
        .getByRole('navigation', { name: 'Navigasi utama' })
        .getByRole('button', { name: 'Upload Dokumen', exact: true })
        .click();
      const filename = randomUUID() + '.bmp';
      await page
        .locator('#upload input[type="file"]')
        .first()
        .setInputFiles({ name: filename, mimeType: 'image/bmp', buffer: randomBytes(161) });
      await page.waitForFunction(
        () => window.classifications.length === 1 && window.classifications[0].signal.aborted,
      );
      await page.waitForFunction(() => !document.querySelector('#upload .tiny-counter'));
      assert.equal(await page.evaluate(() => window.classifications[0].signal.reason.name), 'TimeoutError');
      assert.equal(await page.getByRole('button', { name: `Hapus ${filename}`, exact: true }).count(), 1);
      assert.match(
        await page.locator('#upload .table-category-select').first().innerText(),
        /Perlu Pilih Kategori/,
      );
    } finally {
      await context.close();
    }
  },
);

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
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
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
    await page.evaluate(
      () => new Promise((resolve) => requestAnimationFrame(() => requestAnimationFrame(resolve))),
    );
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

test('minimized source releases its parent panel and remains usable on narrow screens', async () => {
  for (const width of [320, 390, 1280]) {
    const { context, page } = await fixture({ result: true });
    try {
      await page.setViewportSize({ width, height: 900 });
      const trigger = page.getByRole('button', { name: 'Lihat detail Nomor Seri Unit', exact: true });
      await trigger.click();
      const parent = page.locator('.detail-panel');
      const opener = page.getByRole('button', { name: 'Lihat dokumen sumber', exact: true });
      await opener.click();
      const viewer = page.locator('.source-viewer');
      assert.equal(await viewer.evaluate((el) => el.matches(':modal')), true);
      for (let cycle = 0; cycle < 2; cycle++) {
        await viewer.getByRole('button', { name: 'Perkecil dokumen sumber', exact: true }).click();
        await page.waitForFunction(
          () =>
            document.querySelector('.source-viewer')?.open &&
            !document.querySelector('.source-viewer').matches(':modal'),
        );
        assert.equal(await viewer.getAttribute('aria-modal'), 'false');
        await parent.getByRole('button', { name: 'Tutup detail', exact: true }).focus();
        assert.equal(
          await parent
            .getByRole('button', { name: 'Tutup detail', exact: true })
            .evaluate((el) => el === document.activeElement),
          true,
        );
        const bounds = await viewer.boundingBox();
        assert.ok(bounds.x >= 0 && bounds.x + bounds.width <= width + 1, JSON.stringify(bounds));
        const enlarge = viewer.getByRole('button', { name: 'Perbesar dokumen sumber', exact: true });
        const button = await enlarge.boundingBox();
        assert.ok(button.width >= 44 && button.height >= 44);
        assert.ok(button.y >= bounds.y && button.y + button.height <= bounds.y + bounds.height + 1);
        if (!cycle) {
          const directory = fileURLToPath(new URL('../../../logs/checks/documents/', import.meta.url));
          await mkdir(directory, { recursive: true });
          await page.screenshot({ path: resolve(directory, `minimized-${width}.png`) });
        }
        await enlarge.click();
        assert.equal(await viewer.evaluate((el) => el.matches(':modal')), true);
        for (const key of ['Tab', 'Tab', 'Shift+Tab']) {
          await page.keyboard.press(key);
          assert.equal(
            await viewer.evaluate(
              (el) => el.contains(document.activeElement) || document.activeElement === document.body,
            ),
            true,
          );
        }
      }
      await page.keyboard.press('Escape');
      await viewer.waitFor({ state: 'hidden' });
      assert.equal(await parent.isVisible(), true);
      assert.equal(await opener.evaluate((el) => el === document.activeElement), true);
      await opener.click();
      await viewer.getByRole('button', { name: 'Perkecil dokumen sumber', exact: true }).click();
      await parent.getByRole('button', { name: 'Tutup detail', exact: true }).click();
      await parent.waitFor({ state: 'hidden' });
      assert.equal(await viewer.count(), 0);
      assert.equal(await page.evaluate(() => document.body.style.overflow), '');
    } finally {
      await context.close();
    }
  }
});

test('standalone source restores page interaction, focus, and scroll after minimizing and closing', async () => {
  const { context, page } = await fixture();
  try {
    const html = await server.transformIndexHtml(
      '/source-test',
      `<!doctype html><html lang="id"><head><title>Source viewer test</title></head><body><div id="root"></div><script type="module">
      import React from 'react';
      import ReactDOM from 'react-dom/client';
      import { SourceDocumentViewer } from '/src/components/SourceDocumentViewer.tsx';
      import '/src/styles/index.css';
      function Test() {
        const [open, setOpen] = React.useState(false);
        return React.createElement(React.Fragment, null,
          React.createElement('button', { id: 'opener', onClick: () => setOpen(true) }, 'Open source'),
          React.createElement('button', { id: 'background' }, 'Background action'),
          open && React.createElement(SourceDocumentViewer, {
            documentId: 'standalone', title: 'Synthetic source',
            loadDocument: async () => new Blob(['<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>'], { type: 'image/svg+xml' }),
            openExternal: () => {}, close: () => setOpen(false)
          }));
      }
      ReactDOM.createRoot(document.getElementById('root')).render(React.createElement(Test));
      </script></body></html>`,
    );
    await page.route('**/source-test', (route) => route.fulfill({ contentType: 'text/html', body: html }));
    await page.goto(base + 'source-test');
    const opener = page.getByRole('button', { name: 'Open source', exact: true });
    const viewer = page.locator('.source-viewer');
    await opener.click();
    assert.equal(await page.evaluate(() => document.body.style.overflow), 'hidden');
    await viewer.getByRole('button', { name: 'Perkecil dokumen sumber', exact: true }).click();
    await page.getByRole('button', { name: 'Background action', exact: true }).click();
    assert.equal(await page.evaluate(() => document.body.style.overflow), '');
    assert.equal(await viewer.evaluate((el) => el.matches(':modal')), false);
    await viewer.getByRole('button', { name: 'Tutup dokumen sumber', exact: true }).focus();
    await page.keyboard.press('Escape');
    await viewer.waitFor({ state: 'hidden' });
    assert.equal(await opener.evaluate((el) => el === document.activeElement), true);
    await opener.click();
    await viewer.getByRole('button', { name: 'Tutup dokumen sumber', exact: true }).click();
    assert.equal(await page.evaluate(() => document.body.style.overflow), '');
    assert.equal(await opener.evaluate((el) => el === document.activeElement), true);
  } finally {
    await context.close();
  }
});

test('document flows have no uncaught browser errors', () => assert.deepEqual(errors, []));
