// Resumable upload straight to object storage (S3 multipart via signed part URLs).
// The asset id for a file is remembered in localStorage, so after a closed tab or lost connection the same file
// resumes from the parts already stored instead of starting over.
import { api, type Asset } from "./api";

type Start = { asset_id: string; method: "MULTIPART"; part_size: number; parts: number };
type StoredPart = { n: number; etag: string; size: number };

const KEY = "cf-uploads";
const CONCURRENCY = 3;

function fileKey(projectId: string, f: File) {
  return `${projectId}:${f.name}:${f.size}:${f.lastModified}`;
}

function remembered(): Record<string, string> {
  try {
    return JSON.parse(localStorage.getItem(KEY) || "{}");
  } catch {
    return {};
  }
}

function remember(k: string, assetId: string | null) {
  try {
    const m = remembered();
    if (assetId) m[k] = assetId;
    else delete m[k];
    localStorage.setItem(KEY, JSON.stringify(m));
  } catch {
    /* storage unavailable: upload still works, just not resumable across reloads */
  }
}

export async function uploadVideo(
  projectId: string,
  file: File,
  onProgress: (fraction: number, note: string) => void,
  signal?: AbortSignal,
): Promise<Asset> {
  const k = fileKey(projectId, file);
  let assetId = remembered()[k] || null;
  let partSize = 0;
  let total = 0;
  let done: StoredPart[] = [];

  if (assetId) {
    try {
      const r = await api<{ part_size: number; parts: StoredPart[] }>(`/uploads/${assetId}/parts`);
      partSize = r.part_size;
      done = r.parts;
      total = Math.ceil(file.size / partSize);
      onProgress(done.length / total, `Resuming: ${done.length} of ${total} parts already uploaded`);
    } catch {
      assetId = null; // finished, aborted or expired: start fresh
    }
  }
  if (!assetId) {
    const s = await api<Start>("/uploads", {
      json: { project_id: projectId, filename: file.name, size_bytes: file.size, multipart: true },
    });
    assetId = s.asset_id;
    partSize = s.part_size;
    total = s.parts;
    remember(k, assetId);
  }

  const have = new Map(done.map((p) => [p.n, p.etag]));
  const todo = Array.from({ length: total }, (_, i) => i + 1).filter((n) => !have.has(n));
  let uploadedBytes = done.reduce((a, p) => a + p.size, 0);

  async function worker() {
    while (todo.length) {
      if (signal?.aborted) throw new DOMException("Upload paused", "AbortError");
      const batch = todo.splice(0, 1);
      const { urls } = await api<{ urls: Record<string, string> }>(`/uploads/${assetId}/parts`, {
        json: { part_numbers: batch },
      });
      for (const n of batch) {
        const blob = file.slice((n - 1) * partSize, Math.min(file.size, n * partSize));
        const res = await fetch(urls[String(n)], { method: "PUT", body: blob, signal });
        if (!res.ok) throw new Error(`Part ${n} failed (${res.status})`);
        have.set(n, res.headers.get("ETag") || "");
        uploadedBytes += blob.size;
        onProgress(uploadedBytes / file.size, `Uploading ${have.size} of ${total} parts`);
      }
    }
  }
  await Promise.all(Array.from({ length: Math.min(CONCURRENCY, todo.length) }, worker));

  onProgress(1, "Checking the video…");
  const asset = await api<Asset>(`/uploads/${assetId}/complete`, {
    json: { parts: Array.from(have, ([n, etag]) => ({ n, etag })) },
  });
  remember(k, null);
  return asset;
}
