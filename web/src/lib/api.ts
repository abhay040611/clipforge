// Thin client for the ClipForge AI API (same origin via the Next.js /api rewrite).
// Mutating requests carry the double-submit CSRF token from the readable cf_csrf cookie.

export class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
  }
}

function csrfToken(): string {
  if (typeof document === "undefined") return "";
  const m = document.cookie.match(/(?:^|;\s*)cf_csrf=([^;]+)/);
  return m ? decodeURIComponent(m[1]) : "";
}

export async function api<T = unknown>(path: string, init: RequestInit & { json?: unknown } = {}): Promise<T> {
  const { json, headers, ...rest } = init;
  const method = (rest.method || (json !== undefined ? "POST" : "GET")).toUpperCase();
  const res = await fetch(`/api/v1${path}`, {
    ...rest,
    method,
    credentials: "same-origin",
    headers: {
      ...(json !== undefined ? { "Content-Type": "application/json" } : {}),
      ...(method !== "GET" ? { "X-CSRF-Token": csrfToken() } : {}),
      ...headers,
    },
    body: json !== undefined ? JSON.stringify(json) : rest.body,
  });
  const text = await res.text();
  let data: unknown = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = text;
  }
  if (!res.ok) {
    const detail =
      typeof data === "object" && data && "detail" in data
        ? String((data as { detail: unknown }).detail)
        : `Request failed (${res.status})`;
    throw new ApiError(res.status, detail);
  }
  return data as T;
}

// ---- types shared by the pages
export type User = {
  id: string;
  email: string;
  display_name: string | null;
  role: string;
  email_verified: boolean;
  has_password: boolean;
};
export type Job = {
  id: string;
  kind: "analyze" | "moments" | "edit" | "export" | "render";
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  stage: string | null;
  progress: number;
  error: string | null;
  error_code: string | null;
  result: Record<string, unknown> | null;
  asset_id: string | null;
  project_id: string | null;
  credits_held: number;
  created_at: string;
};
export type Dim = { score: number; rationale: string; evidence: number[] };
export type Hook = { style: string; text: string; is_quote: boolean; verified?: string };
export type Candidate = {
  id: string;
  rank: number;
  start: number;
  end: number;
  title: string;
  title_is_quote?: boolean;
  category: string;
  total_score: number;
  method: "llm" | "heuristic";
  score_label: string;
  scores: Record<string, Dim>;
  hooks: Hook[];
  refinements: string[];
  transcript: string;
  duration_s: number;
  why?: string | null;
};
export type Asset = {
  id: string;
  project_id: string | null;
  filename: string | null;
  status: string;
  bytes: number | null;
  duration_s: number | null;
  width?: number | null;
  height?: number | null;
};
export type Project = { id: string; name: string; created_at: string };
export type ExportRow = {
  id: string;
  clip_id: string;
  title: string | null;
  version: number;
  aspect: string;
  resolution: string;
  status: string;
  qc_passed: boolean | null;
  duration_s: number | null;
  created_at: string;
  url: string | null;
  thumbnail_url: string | null;
};

export const PRESETS: Record<string, string> = {
  podcast_viral: "Podcast Viral",
  business_authority: "Business Authority",
  educational: "Educational",
  motivational: "Motivational",
  gaming_highlights: "Gaming Highlights",
  interview: "Interview",
  storytelling: "Storytelling",
  documentary: "Documentary",
  news_commentary: "News Commentary",
  cinematic_reels: "Cinematic Reels",
};

export const DIMENSION_LABELS: Record<string, string> = {
  hook_strength: "Hook",
  curiosity: "Curiosity",
  emotional_intensity: "Emotion",
  information_value: "Information",
  storytelling: "Story",
  context_completeness: "Context",
  retention: "Retention",
  shareability: "Shareability",
  replay: "Replay",
  ending_strength: "Ending",
};

export function fmtTime(s: number): string {
  const m = Math.floor(s / 60);
  const sec = Math.floor(s % 60);
  return `${m}:${String(sec).padStart(2, "0")}`;
}

export function fmtBytes(b: number): string {
  if (b < 1024 ** 2) return `${(b / 1024).toFixed(0)} KB`;
  if (b < 1024 ** 3) return `${(b / 1024 ** 2).toFixed(1)} MB`;
  return `${(b / 1024 ** 3).toFixed(2)} GB`;
}
