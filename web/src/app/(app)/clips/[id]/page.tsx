"use client";
import { CircleAlert, CircleCheck, Download, RefreshCw, Scissors } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { PageHeader, useSession } from "@/components/shell";
import { Badge, Button, Card, Empty, Notice, Progress, Spinner } from "@/components/ui";
import { api, ApiError, fmtTime, type Job } from "@/lib/api";
import { isDone, STAGE_LABELS, useJob } from "@/lib/jobs";

type Clip = {
  id: string;
  title: string | null;
  project_id: string;
  current_version: number;
  versions: { version: number; author: "ai" | "user"; created_at: string }[];
  exports: { id: string; version: number; aspect: string; status: string; qc_passed: boolean | null }[];
  edl: { aspect: string; preset: string; captions: { template: string; language_mode: string }; segments: unknown[]; effects: unknown[]; framing: { mode: string }[] } | null;
};
type ExportDetail = {
  id: string; url: string | null; thumbnail_url: string | null; srt_url: string | null; aspect: string; resolution: string;
  qc: { passed: boolean; checks: { check: string; ok: boolean; detail: string; severity: string }[]; measured: { duration: number; lufs: number } } | null;
};

async function fetchClip(id: string) {
  const c = await api<Clip>(`/clips/${id}`);
  const e = c.exports[0] ? await api<ExportDetail>(`/exports/${c.exports[0].id}`) : null;
  return { c, e };
}

export default function ClipPage() {
  const { id } = useParams<{ id: string }>();
  const { refresh } = useSession();
  const [clip, setClip] = useState<Clip | null>(null);
  const [exp, setExp] = useState<ExportDetail | null>(null);
  const [jobId, setJobId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const job = useJob(jobId);

  const load = useCallback(() => {
    fetchClip(id).then(
      ({ c, e }) => { setClip(c); if (e) setExp(e); },
      (err) => { if (err instanceof ApiError && err.status === 404) setMissing(true); },
    );
  }, [id]);
  useEffect(load, [load]);
  useEffect(() => {
    if (job?.status !== "succeeded") return;
    load();
    refresh();
  }, [job?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const reexport = async () => {
    setError(null);
    try {
      setJobId((await api<Job>(`/clips/${id}/export`, { json: {} })).id);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "Couldn't start the export.");
    }
  };

  if (missing) return <Empty title="Clip not found" />;
  if (!clip) return <Spinner label="Loading clip…" />;
  const portrait = clip.edl?.aspect === "9:16" || clip.edl?.aspect === "4:5";
  const issues = exp?.qc?.checks.filter((c) => !c.ok) || [];

  return (
    <>
      <PageHeader title={clip.title || "Clip"} sub={`Version ${clip.current_version} · ${clip.edl?.aspect} · ${clip.edl?.preset?.replaceAll("_", " ")}`} />
      <div className="grid gap-6 lg:grid-cols-[minmax(0,420px)_1fr]">
        <div>
          {exp?.url ? (
            <video controls src={exp.url} poster={exp.thumbnail_url || undefined} data-testid="clip-player"
              className={`w-full rounded-xl border border-border bg-black ${portrait ? "aspect-[9/16]" : "aspect-video"}`} />
          ) : (
            <Empty title="No export yet" />
          )}
          {exp?.url && (
            <a href={exp.url} className="mt-3 flex items-center justify-center gap-2 rounded-lg border border-border bg-surface-2 px-4 py-2 text-sm hover:border-border-strong" data-testid="download">
              <Download className="size-4" aria-hidden /> Download MP4 ({exp.resolution})
            </a>
          )}
          {exp?.srt_url && (
            <a href={exp.srt_url} className="mt-2 block text-center text-xs text-muted hover:text-text" data-testid="download-srt">Download captions (.srt)</a>
          )}
        </div>
        <div className="space-y-6">
          <Card>
            <h2 className="font-medium">Quality check</h2>
            {exp?.qc ? (
              <div className="mt-3 space-y-2 text-sm">
                <div className="flex items-center gap-2">
                  {exp.qc.passed ? <CircleCheck className="size-4 text-ok" /> : <CircleAlert className="size-4 text-danger" />}
                  {exp.qc.passed ? "Passed" : "Failed"} · {fmtTime(exp.qc.measured.duration)} · {exp.qc.measured.lufs.toFixed(1)} LUFS
                </div>
                {issues.map((c) => <p key={c.check} className="text-xs text-warn">{c.check}: {c.detail}</p>)}
              </div>
            ) : <p className="mt-2 text-sm text-muted">Runs on every export.</p>}
          </Card>
          <Card>
            <h2 className="font-medium">What the AI edit did</h2>
            {clip.edl && (
              <ul className="mt-3 space-y-1.5 text-sm text-muted">
                <li>{clip.edl.segments.length - 1} cut{clip.edl.segments.length === 2 ? "" : "s"} (pauses and filler words removed)</li>
                <li>Captions: {clip.edl.captions.template.replaceAll("_", " ")}{clip.edl.captions.language_mode === "hinglish_latin" ? " · Hinglish" : ""}</li>
                <li>Framing: {clip.edl.framing[0]?.mode === "track" ? "follows the speaker's face" : clip.edl.framing[0]?.mode === "blur" ? "whole frame over a blurred background" : "fixed"}</li>
                <li>{clip.edl.effects.length} punch-in zoom{clip.edl.effects.length === 1 ? "" : "s"}</li>
              </ul>
            )}
            <Link href={`/clips/${id}/edit`} className="mt-4 inline-flex items-center gap-2 rounded-lg bg-gradient-to-r from-accent-strong to-accent-2-strong px-4 py-2 text-sm font-semibold text-on-accent hover:brightness-110" data-testid="open-editor">
              <Scissors className="size-4" aria-hidden /> Open editor
            </Link>
          </Card>
          <Card>
            <div className="flex items-center justify-between">
              <h2 className="font-medium">Versions</h2>
              <Button variant="secondary" onClick={reexport} loading={!!job && !isDone(job)}><RefreshCw className="size-4" aria-hidden /> Export again</Button>
            </div>
            {job && !isDone(job) && <div className="mt-3"><Progress value={job.progress} label={STAGE_LABELS[job.stage || "queued"] || ""} /></div>}
            {(error || job?.status === "failed") && <div className="mt-3"><Notice tone="danger">{error || job?.error}</Notice></div>}
            <ul className="mt-3 space-y-1.5 text-sm">
              {clip.versions.map((v) => (
                <li key={v.version} className="flex items-center justify-between">
                  <span>v{v.version} <Badge tone={v.author === "ai" ? "info" : "accent"}>{v.author === "ai" ? "AI edit" : "Your edit"}</Badge></span>
                  <span className="text-xs text-faint">{new Date(v.created_at).toLocaleString()}</span>
                </li>
              ))}
            </ul>
          </Card>
        </div>
      </div>
    </>
  );
}
