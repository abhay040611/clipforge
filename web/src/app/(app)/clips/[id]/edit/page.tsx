"use client";
import { ArrowLeft, Pause, Play, Redo2, Save, Undo2, Upload } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { AudioPanel, BrollPanel, CaptionsPanel, ClipPanel, FormatPanel, TextPanel } from "@/components/editor/panels";
import { Preview } from "@/components/editor/preview";
import { Timeline } from "@/components/editor/timeline";
import { useSession } from "@/components/shell";
import { Badge, Button, Empty, Notice, Progress, Spinner } from "@/components/ui";
import { api, ApiError, type Asset, type Job } from "@/lib/api";
import { deleteSegment, duration, History, segmentAt, splitAt, type EDL } from "@/lib/edl";
import { isDone, STAGE_LABELS, useJob } from "@/lib/jobs";

type ClipData = { id: string; title: string | null; current_version: number; edl: EDL;
  versions: { version: number; author: "ai" | "user"; created_at: string }[] };
const TABS = ["Clip", "Captions", "Format", "Text", "Audio", "B-roll"] as const;
type Tab = (typeof TABS)[number];

export default function Editor() {
  const { id } = useParams<{ id: string }>();
  const { refresh } = useSession();
  const hist = useRef<History | null>(null);
  const [clip, setClip] = useState<ClipData | null>(null);
  const [edl, setEdl] = useState<EDL | null>(null);
  const [saved, setSaved] = useState<EDL | null>(null);
  const [base, setBase] = useState(0);
  const [draft, setDraft] = useState<EDL | null>(null); // live preview while dragging a trim handle
  const [t, setT] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [selected, setSelected] = useState(0);
  const [tab, setTab] = useState<Tab>("Clip");
  const [src, setSrc] = useState<string | null>(null);
  const [srcInfo, setSrcInfo] = useState({ w: 1920, h: 1080 });
  const [music, setMusic] = useState<Asset[]>([]);
  const [broll, setBroll] = useState<Asset[]>([]);
  const [msg, setMsg] = useState<{ tone: "ok" | "danger" | "warn"; text: string } | null>(null);
  const [busy, setBusy] = useState(false);
  const [exportJob, setExportJob] = useState<string | null>(null);
  const [missing, setMissing] = useState(false);
  const job = useJob(exportJob);
  const [canUndo, setCanUndo] = useState(false);
  const [canRedo, setCanRedo] = useState(false);
  const sync = (h: History) => { setCanUndo(h.canUndo); setCanRedo(h.canRedo); return h.present; };

  const loadSource = useCallback((assetId: string) => {
    Promise.all([api<Asset>(`/assets/${assetId}`), api<{ url: string; proxy: boolean }>(`/assets/${assetId}/preview`)]).then(([a, d]) => {
      setSrcInfo({ w: a.width || 1920, h: a.height || 1080 });
      setSrc(d.url);
    });
  }, []);

  useEffect(() => {
    api<ClipData>(`/clips/${id}`).then(
      (c) => {
        hist.current = new History(c.edl);
        setClip(c); setEdl(c.edl); setSaved(c.edl); setBase(c.current_version);
        loadSource(c.edl.source.asset_id);
      },
      (e) => { if (e instanceof ApiError && e.status === 404) setMissing(true); },
    );
    api<Asset[]>("/assets?kind=music").then(setMusic).catch(() => {});
    api<Asset[]>("/assets?kind=broll").then(setBroll).catch(() => {});
  }, [id, loadSource]);

  const dirty = !!edl && edl !== saved;
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (dirty) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  const apply = useCallback((next: EDL) => {
    if (!hist.current) return;
    hist.current.push(next);
    setEdl(sync(hist.current));
    setT((x) => Math.min(x, Math.max(0, duration(next.segments) - 0.05)));
    setSelected((i) => Math.min(i, next.segments.length - 1));
  }, []);
  const undo = useCallback(() => { if (hist.current) { hist.current.undo(); setEdl(sync(hist.current)); } }, []);
  const redo = useCallback(() => { if (hist.current) { hist.current.redo(); setEdl(sync(hist.current)); } }, []);

  const save = useCallback(async (): Promise<number | null> => {
    if (!edl) return null;
    setBusy(true); setMsg(null);
    try {
      const c = await api<ClipData>(`/clips/${id}/edl`, { method: "PUT", json: { edl, base_version: base } });
      setBase(c.current_version); setSaved(edl); setClip((old) => (old ? { ...old, versions: c.versions, current_version: c.current_version } : old));
      setMsg({ tone: "ok", text: `Saved as version ${c.current_version}.` });
      return c.current_version;
    } catch (e) {
      setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Couldn't save." });
      return null;
    } finally { setBusy(false); }
  }, [edl, base, id]);

  const exportNow = async () => {
    const v = dirty ? await save() : base;
    if (v === null) return;
    try {
      const j = await api<Job>(`/clips/${id}/export`, { json: { version: v } });
      setExportJob(j.id); refresh();
    } catch (e) { setMsg({ tone: "danger", text: e instanceof ApiError ? e.message : "Couldn't start the export." }); }
  };

  const loadVersion = async (v: number) => {
    const r = await api<{ edl: EDL }>(`/clips/${id}/versions/${v}`);
    apply(r.edl);
    setMsg({ tone: "warn", text: `Loaded version ${v}. Save to make it the current version.` });
  };

  // keyboard shortcuts (not while typing in a field)
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const el = e.target as HTMLElement;
      if (el && (el.tagName === "INPUT" || el.tagName === "SELECT" || el.tagName === "TEXTAREA")) return;
      if (!edl) return;
      const mod = e.ctrlKey || e.metaKey;
      if (mod && e.key.toLowerCase() === "z") { e.preventDefault(); if (e.shiftKey) redo(); else undo(); }
      else if (mod && e.key.toLowerCase() === "y") { e.preventDefault(); redo(); }
      else if (mod && e.key.toLowerCase() === "s") { e.preventDefault(); save(); }
      else if (e.key === " ") { e.preventDefault(); setPlaying((p) => !p); }
      else if (e.key.toLowerCase() === "s") apply(splitAt(edl, t));
      else if (e.key === "Delete" || e.key === "Backspace") apply(deleteSegment(edl, selected));
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [edl, t, selected, undo, redo, save, apply]);

  const brollNames = useMemo(() => Object.fromEntries(broll.map((b) => [b.id, b.filename || "clip"])), [broll]);

  if (missing) return <Empty title="Clip not found" />;
  if (!clip || !edl) return <Spinner label="Opening the editor…" />;
  const view = draft || edl;
  const total = duration(view.segments);
  const panelProps = { edl, t, selected, apply, seek: (x: number) => { setPlaying(false); setT(x); } };

  return (
    <div className="space-y-4" data-testid="editor">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-3">
          <Link href={`/clips/${id}`} className="text-muted hover:text-text" aria-label="Back to clip"><ArrowLeft className="size-5" /></Link>
          <h1 className="truncate text-lg font-semibold">{clip.title || "Clip"}</h1>
          <Badge tone={dirty ? "warn" : "neutral"}>{dirty ? "Unsaved changes" : `Version ${base}`}</Badge>
        </div>
        <div className="flex items-center gap-2">
          <Button variant="ghost" onClick={undo} disabled={!canUndo} aria-label="Undo" data-testid="undo"><Undo2 className="size-4" /></Button>
          <Button variant="ghost" onClick={redo} disabled={!canRedo} aria-label="Redo" data-testid="redo"><Redo2 className="size-4" /></Button>
          <select aria-label="Load a version" className="rounded-lg border border-border bg-bg px-2 py-2 text-sm text-muted" value=""
            onChange={(e) => e.target.value && loadVersion(Number(e.target.value))}>
            <option value="">Versions…</option>
            {clip.versions.map((v) => <option key={v.version} value={v.version}>v{v.version} · {v.author === "ai" ? "AI edit" : "your edit"}</option>)}
          </select>
          <Button variant="secondary" onClick={save} disabled={!dirty} loading={busy} data-testid="save"><Save className="size-4" /> Save</Button>
          <Button onClick={exportNow} loading={!!job && !isDone(job)} data-testid="export"><Upload className="size-4" /> Export</Button>
        </div>
      </div>
      {msg && <Notice tone={msg.tone}>{msg.text}</Notice>}
      {job && (
        <div className="rounded-lg border border-border p-3">
          {!isDone(job) && <Progress value={job.progress} label={STAGE_LABELS[job.stage || "queued"] || "Exporting"} />}
          {job.status === "succeeded" && (
            <Notice tone="ok">Export finished. <Link href={`/clips/${id}`} className="underline" data-testid="export-done">Open the clip</Link> to watch or download it.</Notice>
          )}
          {job.status === "failed" && <Notice tone="danger">{job.error}</Notice>}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_360px]">
        <div className="space-y-3">
          <Preview edl={view} src={src} srcW={srcInfo.w} srcH={srcInfo.h} t={t} playing={playing} brollNames={brollNames}
            onTime={setT} onEnd={() => setPlaying(false)} onSrcError={() => loadSource(edl.source.asset_id)} />
          <div className="flex items-center justify-center gap-3">
            <Button variant="secondary" onClick={() => setPlaying((p) => !p)} aria-label={playing ? "Pause" : "Play"} data-testid="play">
              {playing ? <Pause className="size-4" /> : <Play className="size-4" />}
            </Button>
            <span className="tabular-nums text-sm text-muted" data-testid="time">{t.toFixed(1)} / {total.toFixed(1)} s</span>
          </div>
        </div>
        <div className="rounded-xl border border-border bg-surface">
          <div className="flex overflow-x-auto border-b border-border" role="tablist">
            {TABS.map((x) => (
              <button key={x} role="tab" aria-selected={tab === x} onClick={() => setTab(x)}
                className={`shrink-0 px-3 py-2.5 text-sm ${tab === x ? "border-b-2 border-accent text-text" : "text-muted hover:text-text"}`}>{x}</button>
            ))}
          </div>
          <div className="max-h-[60vh] overflow-auto p-4">
            {tab === "Clip" && <ClipPanel {...panelProps} />}
            {tab === "Captions" && <CaptionsPanel {...panelProps} />}
            {tab === "Format" && <FormatPanel {...panelProps} srcW={srcInfo.w} srcH={srcInfo.h} />}
            {tab === "Text" && <TextPanel {...panelProps} />}
            {tab === "Audio" && <AudioPanel {...panelProps} music={music} onAsset={(a) => setMusic((m) => [a, ...m])} />}
            {tab === "B-roll" && <BrollPanel {...panelProps} broll={broll} onAsset={(a) => setBroll((b) => [a, ...b])} />}
          </div>
        </div>
      </div>

      <div className="rounded-xl border border-border bg-surface p-4">
        <Timeline edl={edl} t={t} selected={selected}
          onSeek={(x) => { setPlaying(false); setT(x); setSelected(segmentAt(x, edl.segments)); }}
          onSelect={setSelected} onPreview={setDraft} onCommit={apply} />
      </div>
    </div>
  );
}
