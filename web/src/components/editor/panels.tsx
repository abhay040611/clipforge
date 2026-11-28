"use client";
import { Plus, Scissors, Trash2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui";
import { api, type Asset } from "@/lib/api";
import { OUTPUT, TEMPLATE_SIZE } from "@/components/editor/preview";
import { deleteSegment, duration, setAspect, splitAt, trimSegment, type Aspect, type EDL } from "@/lib/edl";

type P = { edl: EDL; t: number; selected: number; apply: (e: EDL) => void; seek: (t: number) => void };
const num = (v: string, d: number) => (Number.isFinite(parseFloat(v)) ? parseFloat(v) : d);
const r2 = (v: number) => Math.round(v * 100) / 100;

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return <label className="flex items-center justify-between gap-3 text-sm"><span className="text-muted">{label}</span>{children}</label>;
}
const input = "w-24 rounded-md border border-border bg-bg px-2 py-1 text-right text-sm tabular-nums focus:border-accent/60 focus:outline-none";

export function ClipPanel({ edl, t, selected, apply, seek }: P) {
  const s = edl.segments[selected] || edl.segments[0];
  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        <Button variant="secondary" onClick={() => apply(splitAt(edl, t))} data-testid="split"><Scissors className="size-4" /> Split at playhead</Button>
        <Button variant="danger" disabled={edl.segments.length <= 1} onClick={() => apply(deleteSegment(edl, selected))} data-testid="delete-segment"><Trash2 className="size-4" /> Delete segment</Button>
      </div>
      <p className="text-xs text-faint">Shortcuts: Space play/pause · S split · Delete remove segment · Ctrl+Z undo · Ctrl+Shift+Z redo</p>
      <div className="space-y-2 rounded-lg border border-border p-3">
        <div className="text-xs uppercase tracking-wide text-faint">Segment {selected + 1} of {edl.segments.length} (source time)</div>
        <Row label="Starts at (s)"><input aria-label="Segment start" className={input} type="number" step="0.1" value={r2(s.src_in)} onChange={(e) => apply(trimSegment(edl, selected, { src_in: num(e.target.value, s.src_in) }))} /></Row>
        <Row label="Ends at (s)"><input aria-label="Segment end" className={input} type="number" step="0.1" value={r2(s.src_out)} onChange={(e) => apply(trimSegment(edl, selected, { src_out: num(e.target.value, s.src_out) }))} /></Row>
      </div>
      <div className="text-sm text-muted">Clip length: <span className="tabular-nums text-text" data-testid="clip-length">{duration(edl.segments).toFixed(2)} s</span></div>
      <ul className="max-h-40 space-y-1 overflow-auto text-xs">
        {edl.segments.map((x, i) => (
          <li key={i}><button onClick={() => seek(edl.segments.slice(0, i).reduce((a, y) => a + y.src_out - y.src_in, 0))}
            className={`w-full rounded px-2 py-1 text-left tabular-nums ${i === selected ? "bg-accent/10 text-text" : "text-muted hover:bg-surface-2"}`}>
            {i + 1}. {x.src_in.toFixed(2)}–{x.src_out.toFixed(2)} s
          </button></li>
        ))}
      </ul>
    </div>
  );
}

const TEMPLATES: Record<string, string> = { bold_pop: "Bold pop", clean_subtitle: "Clean subtitle", karaoke: "Karaoke", boxed: "Boxed", minimal: "Minimal" };

export function CaptionsPanel({ edl, t, apply, seek }: P) {
  const c = edl.captions;
  const set = (patch: Partial<EDL["captions"]>) => apply({ ...edl, captions: { ...c, ...patch } });
  const activeIdx = c.words.findIndex((w) => t >= w.t && t <= w.t + w.d);
  const styleSize = Math.round((TEMPLATE_SIZE[c.template] ?? 0.04) * OUTPUT[edl.aspect][1]); // what "style default" renders at
  return (
    <div className="space-y-4">
      <Row label="Show captions"><input type="checkbox" checked={c.enabled} onChange={(e) => set({ enabled: e.target.checked })} className="accent-[var(--accent)]" /></Row>
      <Row label="Style">
        <select aria-label="Caption style" className={`${input} w-40 text-left`} value={c.template} onChange={(e) => set({ template: e.target.value })}>
          {Object.entries(TEMPLATES).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
      </Row>
      <Row label="Words per card"><input aria-label="Words per card" className={input} type="number" min={1} max={12} value={c.words_per_card} onChange={(e) => set({ words_per_card: Math.max(1, Math.min(12, Math.round(num(e.target.value, 3)))) })} /></Row>
      <Row label="Size">
        <span className="flex items-center gap-2">
          <input aria-label="Caption size" type="range" min={24} max={160} value={c.font_size ?? Math.min(160, styleSize)} onChange={(e) => set({ font_size: Number(e.target.value) })} className="accent-[var(--accent)]" />
          <button className="text-xs text-faint hover:text-text" onClick={() => set({ font_size: null })}>{c.font_size ? `${c.font_size}px · reset` : `style default (${styleSize}px)`}</button>
        </span>
      </Row>
      <Row label="Position (from top)">
        <input aria-label="Caption position" type="range" min={10} max={92} value={Math.round(c.position.y * 100)} onChange={(e) => set({ position: { ...c.position, y: Number(e.target.value) / 100 } })} className="accent-[var(--accent)]" />
      </Row>
      <div>
        <div className="mb-2 text-xs uppercase tracking-wide text-faint">Words ({c.words.length}) · click a time to jump, star to emphasise</div>
        <ol className="max-h-72 space-y-1 overflow-auto pr-1" data-testid="caption-words">
          {c.words.map((w, i) => (
            <li key={i} className={`flex items-center gap-2 rounded px-1 ${i === activeIdx ? "bg-accent/10" : ""}`}>
              <button className="w-12 shrink-0 text-left text-[10px] tabular-nums text-faint hover:text-text" onClick={() => seek(w.t)}>{w.t.toFixed(2)}</button>
              <input aria-label={`Caption word ${i + 1}`} className="min-w-0 flex-1 rounded border border-transparent bg-transparent px-1 py-0.5 text-sm hover:border-border focus:border-accent/60 focus:outline-none"
                value={w.text} maxLength={64}
                onChange={(e) => { const words = c.words.slice(); words[i] = { ...w, text: e.target.value || " " }; set({ words }); }} />
              <button aria-label={w.emph ? "Remove emphasis" : "Emphasise"} className={w.emph ? "text-accent-2" : "text-faint hover:text-text"}
                onClick={() => { const words = c.words.slice(); words[i] = { ...w, emph: !w.emph }; set({ words }); }}>★</button>
            </li>
          ))}
        </ol>
      </div>
    </div>
  );
}

export function FormatPanel({ edl, apply, srcW, srcH }: P & { srcW: number; srcH: number }) {
  const opts: [Aspect, string][] = [["9:16", "Shorts, Reels, TikTok"], ["1:1", "Square feed"], ["4:5", "Portrait feed"], ["16:9", "YouTube"]];
  return (
    <div className="grid grid-cols-2 gap-2">
      {opts.map(([a, label]) => (
        <button key={a} onClick={() => apply(setAspect(edl, a, srcW, srcH))} data-testid={`aspect-${a}`}
          className={`rounded-lg border p-3 text-left ${edl.aspect === a ? "border-accent bg-accent/10" : "border-border hover:border-border-strong"}`}>
          <div className="font-medium">{a}</div><div className="text-xs text-muted">{label}</div>
        </button>
      ))}
      <p className="col-span-2 text-xs text-faint">Face-tracked framing keeps following the same person in the new format.</p>
    </div>
  );
}

export function TextPanel({ edl, t, apply }: P) {
  const total = duration(edl.segments);
  const setTitle = (i: number, patch: Partial<EDL["titles"][number]>) => {
    const titles = edl.titles.slice();
    titles[i] = { ...titles[i], ...patch };
    apply({ ...edl, titles });
  };
  return (
    <div className="space-y-5">
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs uppercase tracking-wide text-faint">Titles</span>
          <Button variant="secondary" data-testid="add-title" onClick={() => apply({ ...edl, titles: [...edl.titles, { t: Math.min(t, Math.max(0, total - 2)), d: Math.min(2, total), text: "New title", style: "card" }].sort((a, b) => a.t - b.t) })}><Plus className="size-4" /> At playhead</Button>
        </div>
        {edl.titles.map((x, i) => (
          <div key={i} className="space-y-2 rounded-lg border border-border p-2">
            <input aria-label={`Title ${i + 1} text`} className="w-full rounded border border-border bg-bg px-2 py-1 text-sm" value={x.text} maxLength={200} onChange={(e) => setTitle(i, { text: e.target.value || " " })} />
            <div className="flex items-center gap-2 text-xs text-muted">
              at <input aria-label={`Title ${i + 1} start`} className={`${input} w-16`} type="number" step="0.1" value={r2(x.t)} onChange={(e) => setTitle(i, { t: Math.max(0, Math.min(total - 0.2, num(e.target.value, x.t))) })} />
              for <input aria-label={`Title ${i + 1} length`} className={`${input} w-16`} type="number" step="0.1" value={r2(x.d)} onChange={(e) => setTitle(i, { d: Math.max(0.2, Math.min(total - x.t, num(e.target.value, x.d))) })} /> s
              <button className="ml-auto text-danger" aria-label={`Delete title ${i + 1}`} onClick={() => apply({ ...edl, titles: edl.titles.filter((_, k) => k !== i) })}><Trash2 className="size-4" /></button>
            </div>
          </div>
        ))}
      </div>
      <div className="space-y-2">
        <div className="flex items-center justify-between">
          <span className="text-xs uppercase tracking-wide text-faint">Punch-in zooms</span>
          <Button variant="secondary" onClick={() => apply({ ...edl, effects: [...edl.effects, { t: Math.min(t, Math.max(0, total - 1.2)), d: Math.min(1.2, total), type: "punch_in" as const, scale: 1.1 }].sort((a, b) => a.t - b.t) })}><Plus className="size-4" /> At playhead</Button>
        </div>
        {edl.effects.map((x, i) => (
          <div key={i} className="flex items-center gap-2 text-xs text-muted">
            <span className="tabular-nums">{x.t.toFixed(1)} s</span>
            <input aria-label={`Zoom ${i + 1} strength`} type="range" min={100} max={200} value={Math.round(x.scale * 100)} onChange={(e) => { const effects = edl.effects.slice(); effects[i] = { ...x, scale: Number(e.target.value) / 100 }; apply({ ...edl, effects }); }} className="flex-1 accent-[var(--accent)]" />
            <span className="w-10 tabular-nums">{x.scale.toFixed(2)}×</span>
            <button aria-label={`Delete zoom ${i + 1}`} className="text-danger" onClick={() => apply({ ...edl, effects: edl.effects.filter((_, k) => k !== i) })}><Trash2 className="size-4" /></button>
          </div>
        ))}
      </div>
    </div>
  );
}

function AssetUpload({ kind, onDone }: { kind: "music" | "broll"; onDone: (a: Asset) => void }) {
  const [rights, setRights] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const accept = kind === "music" ? ".mp3,.wav,.m4a,.aac" : ".mp4,.mov,.mkv,.webm,.m4v";
  const pick = async (f: File | undefined, projectId: string | null) => {
    if (!f) return;
    setBusy(true); setErr(null);
    try {
      const pid = projectId || (await api<{ id: string }>("/projects", { json: { name: "Editor assets" } })).id;
      const t = await api<{ asset_id: string; url: string; headers: Record<string, string> }>("/uploads", {
        json: { project_id: pid, filename: f.name, size_bytes: f.size, kind, rights_confirmed: rights } });
      const put = await fetch(t.url, { method: "PUT", body: f, headers: t.headers });
      if (!put.ok) throw new Error("Upload failed");
      onDone(await api<Asset>(`/uploads/${t.asset_id}/complete`, { json: {} }));
    } catch (e) { setErr((e as Error).message); } finally { setBusy(false); }
  };
  return (
    <div className="space-y-2 rounded-lg border border-dashed border-border p-3 text-xs">
      <label className="flex items-start gap-2 text-muted">
        <input type="checkbox" checked={rights} onChange={(e) => setRights(e.target.checked)} className="mt-0.5 accent-[var(--accent)]" />
        I own this {kind === "music" ? "music" : "footage"} or have a licence to use it.
      </label>
      <input type="file" accept={accept} disabled={!rights || busy} aria-label={`Upload ${kind}`} onChange={(e) => pick(e.target.files?.[0], null)} className="text-muted file:mr-2 file:rounded file:border-0 file:bg-surface-2 file:px-2 file:py-1 file:text-text" />
      {busy && <div className="text-muted">Uploading…</div>}
      {err && <div className="text-danger">{err}</div>}
    </div>
  );
}

export function AudioPanel({ edl, apply, music, onAsset }: P & { music: Asset[]; onAsset: (a: Asset) => void }) {
  const a = edl.audio;
  const set = (patch: Partial<EDL["audio"]>) => apply({ ...edl, audio: { ...a, ...patch } });
  return (
    <div className="space-y-4">
      <Row label="Voice cleanup"><input type="checkbox" checked={a.enhance} onChange={(e) => set({ enhance: e.target.checked })} className="accent-[var(--accent)]" /></Row>
      <Row label="Noise reduction"><input type="checkbox" checked={a.denoise} onChange={(e) => set({ denoise: e.target.checked })} className="accent-[var(--accent)]" /></Row>
      <Row label="Loudness target">
        <select aria-label="Loudness target" className={`${input} w-40 text-left`} value={a.target_lufs} onChange={(e) => set({ target_lufs: Number(e.target.value) })}>
          <option value={-14}>-14 LUFS (social)</option><option value={-16}>-16 LUFS (podcast)</option><option value={-12}>-12 LUFS (loud)</option>
        </select>
      </Row>
      <div className="space-y-2 border-t border-border pt-4">
        <div className="text-xs uppercase tracking-wide text-faint">Background music</div>
        <select aria-label="Background music" className={`${input} w-full text-left`} value={a.music?.asset_id || ""}
          onChange={(e) => set({ music: e.target.value ? { asset_id: e.target.value, license: "user_upload", gain_db: a.music?.gain_db ?? -18, duck: a.music?.duck ?? true } : null })}>
          <option value="">None</option>
          {music.map((m) => <option key={m.id} value={m.id}>{m.filename}</option>)}
        </select>
        {a.music && (
          <>
            <Row label={`Music level (${a.music.gain_db} dB)`}><input aria-label="Music level" type="range" min={-40} max={-6} value={a.music.gain_db} onChange={(e) => set({ music: { ...a.music!, gain_db: Number(e.target.value) } })} className="accent-[var(--accent)]" /></Row>
            <Row label="Lower music under speech"><input type="checkbox" checked={a.music.duck} onChange={(e) => set({ music: { ...a.music!, duck: e.target.checked } })} className="accent-[var(--accent)]" /></Row>
          </>
        )}
        <AssetUpload kind="music" onDone={(m) => { onAsset(m); set({ music: { asset_id: m.id, license: "user_upload", gain_db: -18, duck: true } }); }} />
      </div>
    </div>
  );
}

export function BrollPanel({ edl, t, apply, broll, onAsset }: P & { broll: Asset[]; onAsset: (a: Asset) => void }) {
  const total = duration(edl.segments);
  const [pick, setPick] = useState("");
  const add = (assetId: string) => {
    const start = Math.min(t, Math.max(0, total - 2.5));
    const next = [...edl.broll, { t: start, d: Math.min(2.5, total - start), asset_id: assetId, license: "user_upload" as const, transition: "crossfade" }]
      .sort((x, y) => x.t - y.t);
    if (next.some((x, i) => i && next[i - 1].t + next[i - 1].d > x.t + 1e-6)) return; // no overlapping cut-ins
    apply({ ...edl, broll: next });
  };
  return (
    <div className="space-y-4">
      <div className="flex gap-2">
        <select aria-label="B-roll clip" className={`${input} min-w-0 flex-1 text-left`} value={pick} onChange={(e) => setPick(e.target.value)}>
          <option value="">Choose your footage…</option>
          {broll.map((b) => <option key={b.id} value={b.id}>{b.filename}</option>)}
        </select>
        <Button variant="secondary" disabled={!pick} onClick={() => add(pick)}><Plus className="size-4" /> At playhead</Button>
      </div>
      {edl.broll.map((b, i) => (
        <div key={i} className="space-y-1 rounded-lg border border-border p-2 text-xs text-muted">
          <select aria-label={`Replace b-roll ${i + 1}`} className={`${input} w-full text-left`} value={b.asset_id}
            onChange={(e) => { const items = edl.broll.slice(); items[i] = { ...b, asset_id: e.target.value }; apply({ ...edl, broll: items }); }}>
            {broll.map((x) => <option key={x.id} value={x.id}>{x.filename}</option>)}
          </select>
          <div className="flex items-center gap-2">
            {b.t.toFixed(1)}–{(b.t + b.d).toFixed(1)} s
            <button className="ml-auto text-danger" aria-label={`Delete b-roll ${i + 1}`} onClick={() => apply({ ...edl, broll: edl.broll.filter((_, k) => k !== i) })}><Trash2 className="size-4" /></button>
          </div>
        </div>
      ))}
      <AssetUpload kind="broll" onDone={onAsset} />
      <p className="text-xs text-faint">Only footage you own or license. It replaces the picture for its duration; the voice keeps playing.</p>
    </div>
  );
}
