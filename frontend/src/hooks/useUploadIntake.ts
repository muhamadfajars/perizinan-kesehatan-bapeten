import { useCallback, useEffect, useRef, useState } from 'react';
import type { Dispatch, MutableRefObject, SetStateAction } from 'react';
import type { AnalysisResult } from '../api';
import { categoryById } from '../data/categories';
import { classifyFile } from '../lib/classifier';
import { fileDigest, hasSameContent } from '../lib/fileIdentity';
import { ID, MAX_FILE, SUPPORTED_EXTENSIONS } from '../lib/presentation';
import { applyClassification } from '../lib/uploadState';
import type { CategoryId, UploadItem } from '../types/models';
import type { Toast } from '../types/workspace';

type Options = {
  items: UploadItem[];
  working: boolean;
  categorySaveLock: MutableRefObject<boolean>;
  setItems: Dispatch<SetStateAction<UploadItem[]>>;
  setResult: Dispatch<SetStateAction<AnalysisResult | null>>;
  announce: (tone: NonNullable<Toast>['tone'], message: string) => void;
};

export function useUploadIntake(options: Options) {
  const latest = useRef(options);
  latest.current = options;
  const queue = useRef(Promise.resolve());
  const generation = useRef(0);
  const classifications = useRef(new Set<AbortController>());
  const intakeBusyRef = useRef(0);
  const [intaking, setIntaking] = useState(false);
  const cancelIntake = useCallback(() => {
    generation.current++;
    for (const controller of classifications.current) controller.abort();
    classifications.current.clear();
  }, []);
  useEffect(() => cancelIntake, [cancelIntake]);

  const acceptFiles = useCallback(
    (files: FileList | File[] | null, category?: CategoryId, subtype?: string) => {
      const incoming = Array.from(files ?? []);
      if (!incoming.length || latest.current.working || latest.current.categorySaveLock.current) {
        return Promise.resolve([] as UploadItem[]);
      }
      const version = generation.current;
      intakeBusyRef.current++;
      setIntaking(true);
      const task = queue.current.then(async () => {
        if (version !== generation.current) return [];
        const valid = incoming.filter(
          (file) =>
            SUPPORTED_EXTENSIONS.has(file.name.split('.').pop()?.toLowerCase() ?? '') &&
            file.size > 0 &&
            file.size <= MAX_FILE,
        );
        const invalid = incoming.length - valid.length;
        const accepted: UploadItem[] = [];
        let duplicates = 0;
        for (const file of valid) {
          if (version !== generation.current) return [];
          const sha256 = await fileDigest(file);
          if (version !== generation.current) return [];
          let duplicate = false;
          for (const item of [...latest.current.items, ...accepted]) {
            const same = await hasSameContent(file, sha256, item);
            if (version !== generation.current) return [];
            if (same) {
              if (accepted.includes(item) || latest.current.items.some((current) => current.id === item.id)) {
                duplicate = true;
                break;
              }
            }
          }
          if (duplicate) {
            duplicates++;
            continue;
          }
          accepted.push({
            id: ID(),
            name: file.name,
            size: file.size,
            file,
            sha256,
            category: category ?? 'unknown',
            subtype,
            detectedLayer: category ? 1 : 0,
            detectionReason: category
              ? 'Ditambahkan manual ke kategori'
              : 'Sedang memeriksa nama dan isi dokumen…',
            isClassifying: !category,
            addedAt: new Date().toISOString(),
          });
        }
        if (version !== generation.current) return [];
        const { working, categorySaveLock, setItems, setResult, announce } = latest.current;
        if (working || categorySaveLock.current) {
          announce(
            'warning',
            'Penambahan berkas tertunda karena operasi lain berjalan. Pilih kembali berkas setelah selesai.',
          );
          return [];
        }
        if (accepted.length) {
          latest.current = { ...latest.current, items: [...latest.current.items, ...accepted] };
          setItems((current) => [...current, ...accepted]);
          setResult(null);
        }
        const notes = [
          `${accepted.length} berkas ditambahkan${category ? ` untuk kategori ${categoryById(category)?.name}` : ''}.`,
          invalid ? `${invalid} berkas ditolak. Gunakan PDF/gambar/DOCX, maksimal 40 MB per berkas.` : '',
          duplicates
            ? `${duplicates} berkas dengan isi yang sama sudah ada dalam daftar. Ubah kategori melalui daftar dokumen jika diperlukan.`
            : '',
          !category && accepted.length ? 'Pengenalan isi dokumen sedang berjalan.' : '',
        ]
          .filter(Boolean)
          .join(' ');
        announce(invalid || duplicates ? 'warning' : category ? 'success' : 'info', notes);
        return accepted;
      });
      // Serialize intake only; classification keeps its existing two-worker limit.
      queue.current = task.then(
        () => undefined,
        () => undefined,
      );
      return task.finally(() => {
        intakeBusyRef.current--;
        setIntaking(intakeBusyRef.current > 0);
      });
    },
    [],
  );

  const addFiles = useCallback(
    async (category: CategoryId, files: FileList | File[] | null, subtype?: string) => {
      await acceptFiles(files, category, subtype);
    },
    [acceptFiles],
  );

  const handleBatchFiles = useCallback(
    async (files: FileList | File[] | null) => {
      const version = generation.current;
      const pending = await acceptFiles(files);
      if (version !== generation.current || !pending.length) return;
      const controller = new AbortController();
      classifications.current.add(controller);
      const active = () => version === generation.current && !controller.signal.aborted;
      let cursor = 0;
      const worker = async () => {
        while (active() && cursor < pending.length) {
          const item = pending[cursor++];
          if (!latest.current.items.some((current) => current.id === item.id && current.isClassifying))
            continue;
          const res = await classifyFile(item.file!, controller.signal);
          if (!active()) return;
          latest.current.setItems((current) =>
            active() ? current.map((it) => (it.id === item.id ? applyClassification(it, res) : it)) : current,
          );
        }
      };
      try {
        await Promise.all([worker(), worker()]);
      } catch (error) {
        if (!controller.signal.aborted) throw error;
      } finally {
        classifications.current.delete(controller);
      }
    },
    [acceptFiles],
  );

  return { addFiles, handleBatchFiles, intaking, intakeBusyRef, cancelIntake };
}
