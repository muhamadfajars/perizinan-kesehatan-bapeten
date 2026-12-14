import { test } from 'node:test';
import assert from 'node:assert/strict';
import { randomBytes, createHash } from 'node:crypto';
import { fileDigest, hasSameContent } from '../src/lib/fileIdentity.ts';
import type { UploadItem } from '../src/types/models.ts';

const item = (file?: File, sha256?: string): UploadItem => ({
  id: 'existing',
  name: file?.name ?? 'restored.pdf',
  size: file?.size ?? 64,
  category: 'label',
  addedAt: '',
  file,
  sha256,
});

test('same name and size never replace a comparison of content', async () => {
  for (const size of [1, 64, 4096]) {
    const bytes = randomBytes(size);
    const changed = Buffer.from(bytes);
    changed[size - 1] ^= 1;
    const first = new File([bytes], 'scan.pdf');
    const second = new File([changed], 'scan.pdf');
    assert.equal(await hasSameContent(second, await fileDigest(second), item(first)), false);
    const renamed = new File([bytes], 'renamed.pdf');
    assert.equal(await hasSameContent(renamed, await fileDigest(renamed), item(first)), true);
  }
});

test('server fingerprints recognize restored documents without a local File', async () => {
  const bytes = randomBytes(64);
  const file = new File([bytes], 'new-name.pdf');
  const digest = createHash('sha256').update(bytes).digest('hex');
  assert.equal(await fileDigest(file), digest);
  assert.equal(await hasSameContent(file, digest, item(undefined, digest)), true);
  assert.equal(await hasSameContent(file, digest, item(undefined, '0'.repeat(64))), false);
  assert.equal(await hasSameContent(file, undefined, item(undefined, digest)), false);
});

test('HTTP without Web Crypto still compares bytes across chunk boundaries', async () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
  Object.defineProperty(globalThis, 'crypto', { value: {}, configurable: true });
  try {
    const bytes = randomBytes(1024 * 1024 + 17);
    const first = new File([bytes], 'scan.pdf');
    const copy = new File([bytes], 'other.pdf');
    const changed = Buffer.from(bytes);
    changed[changed.length - 1] ^= 1;
    const other = new File([changed], 'scan.pdf');
    assert.equal(await fileDigest(first), undefined);
    assert.equal(await hasSameContent(copy, undefined, item(first)), true);
    assert.equal(await hasSameContent(other, undefined, item(first)), false);
    const unreadable = new File([bytes], 'unreadable.pdf');
    unreadable.slice = () => {
      throw new Error('read failed');
    };
    assert.equal(await hasSameContent(copy, undefined, item(unreadable)), false);
  } finally {
    Object.defineProperty(globalThis, 'crypto', original!);
  }
});
