import type { UploadItem } from '../types/models';

const digests = new WeakMap<File, Promise<string | undefined>>();
const CHUNK_SIZE = 1024 * 1024;

export function fileDigest(file: File): Promise<string | undefined> {
  let digest = digests.get(file);
  if (!digest) {
    digest = (async () => {
      // Web Crypto is unavailable on some HTTP intranet deployments.
      if (!globalThis.crypto?.subtle) return undefined;
      const bytes = await file.arrayBuffer();
      const hash = await crypto.subtle.digest('SHA-256', bytes);
      return Array.from(new Uint8Array(hash), (byte) => byte.toString(16).padStart(2, '0')).join('');
    })().catch(() => undefined);
    digests.set(file, digest);
  }
  return digest;
}

async function equalBytes(first: File, second: File): Promise<boolean> {
  for (let offset = 0; offset < first.size; offset += CHUNK_SIZE) {
    const [a, b] = await Promise.all([
      first.slice(offset, offset + CHUNK_SIZE).arrayBuffer(),
      second.slice(offset, offset + CHUNK_SIZE).arrayBuffer(),
    ]);
    const left = new Uint8Array(a);
    const right = new Uint8Array(b);
    if (left.length !== right.length || left.some((byte, index) => byte !== right[index])) return false;
  }
  return true;
}

export async function hasSameContent(
  file: File,
  digest: string | undefined,
  item: UploadItem,
): Promise<boolean> {
  if (file.size !== item.size) return false;
  try {
    const existingDigest = item.sha256 ?? (item.file ? await fileDigest(item.file) : undefined);
    if (digest && existingDigest) return digest === existingDigest;
    if (item.file) return await equalBytes(file, item.file);
  } catch {
    // An unreadable or unidentified file must not cause another upload to be discarded.
  }
  return false;
}
