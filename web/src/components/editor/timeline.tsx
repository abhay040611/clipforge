"use client";
// Timeline: one block per kept segment (width = its length on the output), drag the edges to trim, click to seek.
// Tracks below show captions, titles, punch-ins and b-roll. Dragging previews live; the edit is committed on release
// (one undo step per drag).
import { useRef, useState } from "react";
import { duration, trimSegment, type EDL } from "@/lib/edl";

type Props = {
  edl: EDL; t: number; selected: number;
  onSeek: (t: number) => void; onSelect: (i: number) => void;
  onPreview: (e: EDL | null) => void; onCommit: (e: EDL) => void;
};

const fmt = (s: number) => `${Math.floor(s / 60)}:${(s % 60).toFixed(1).padStart(4, "0")}`;

export function Timeline({ edl, t, selected, onSeek, onSelect, onPreview, onCommit }: Props) {
  const track = useRef<HTMLDivElement>(null);
  const drag = useRef<{ i: number; edge: "in" | "out"; x0: number; base: EDL; v0: number } | null>(null);
  const [live, setLive] = useState<EDL | null>(null);
  const view = live || edl;
  const total = Math.max(0.1, duration(view.segments));
  const pct = (x: number) => `${(x / total) * 100}%`;

  const pxPerSec = () => (track.current?.clientWidth || 1) / total;

  const startDrag = (e: React.PointerEvent, i: number, edge: "in" | "out") => {
    e.stopPropagation();
    (e.target as HTMLElement).setPointerCapture(e.pointerId);
    const s = edl.segments[i];
    drag.current = { i, edge, x0: e.clientX, base: edl, v0: edge === "in" ? s.src_in : s.src_out };
    onSelect(i);
  };
  const move = (e: React.PointerEvent) => {
    const d = drag.current;
    if (!d) return;
    const dt = (e.clientX - d.x0) / pxPerSec();
    const next = trimSegment(d.base, d.i, d.edge === "in" ? { src_in: d.v0 + dt } : { src_out: d.v0 + dt });
    setLive(next);
    onPreview(next);
  };
  const end = () => {
    if (drag.current && live) onCommit(live);
    drag.current = null;
    setLive(null);
    onPreview(null);
  };
  const seek = (e: React.MouseEvent) => {
    const r = track.current!.getBoundingClientRect();
    onSeek(Math.max(0, Math.min(total, ((e.clientX - r.left) / r.width) * total)));
  };

  const starts = view.segments.map((_, i) => view.segments.slice(0, i).reduce((a, s) => a + s.src_out - s.src_in, 0));
  return (
    <div className="select-none space-y-1.5" onPointerMove={move} onPointerUp={end} onPointerCancel={end}>
      <div className="flex justify-between text-[10px] tabular-nums text-faint"><span>0:00.0</span><span>{fmt(total)}</span></div>
      <div ref={track} className="relative cursor-pointer" onClick={seek} data-testid="timeline">
        <div className="flex h-14 gap-px overflow-hidden rounded-lg">
          {view.segments.map((s, i) => {
            const len = s.src_out - s.src_in;
            const start = starts[i];
            return (
              <div key={i} data-testid={`segment-${i}`}
                className={`group relative h-full min-w-[6px] ${i === selected ? "bg-accent/30 ring-1 ring-inset ring-accent" : "bg-surface-2 hover:bg-border"}`}
                style={{ width: pct(len) }}
                onClick={(e) => { e.stopPropagation(); onSelect(i); seek(e); }}
                title={`Segment ${i + 1}: source ${fmt(s.src_in)}–${fmt(s.src_out)} (${len.toFixed(1)} s), starts at ${fmt(start)}`}>
                <span className="pointer-events-none absolute left-2 top-1 text-[10px] text-muted">{len.toFixed(1)}s</span>
                <div role="slider" aria-label={`Trim start of segment ${i + 1}`} aria-valuenow={s.src_in} tabIndex={-1}
                  onPointerDown={(e) => startDrag(e, i, "in")}
                  className="absolute inset-y-0 left-0 w-2 cursor-ew-resize bg-accent/0 group-hover:bg-accent/60" data-testid={`trim-in-${i}`} />
                <div role="slider" aria-label={`Trim end of segment ${i + 1}`} aria-valuenow={s.src_out} tabIndex={-1}
                  onPointerDown={(e) => startDrag(e, i, "out")}
                  className="absolute inset-y-0 right-0 w-2 cursor-ew-resize bg-accent/0 group-hover:bg-accent/60" data-testid={`trim-out-${i}`} />
              </div>
            );
          })}
        </div>
        <div className="pointer-events-none absolute inset-y-[-4px] w-0.5 bg-text" style={{ left: pct(Math.min(t, total)) }} data-testid="playhead" />
      </div>
      <Track label="Captions" items={view.captions.words.map((w) => ({ t: w.t, d: Math.max(0.04, w.d) }))} total={total} color="bg-muted/50" thin />
      <Track label="Titles" items={view.titles} total={total} color="bg-accent-2/70" />
      <Track label="Zooms" items={view.effects} total={total} color="bg-accent/70" />
      <Track label="B-roll" items={view.broll} total={total} color="bg-info/70" />
    </div>
  );
}

function Track({ label, items, total, color, thin }: { label: string; items: { t: number; d: number }[]; total: number; color: string; thin?: boolean }) {
  return (
    <div className="flex items-center gap-2">
      <span className="w-14 shrink-0 text-[10px] text-faint">{label}</span>
      <div className={`relative flex-1 rounded bg-surface ${thin ? "h-2" : "h-3"}`}>
        {items.map((x, i) => (
          <div key={i} className={`absolute inset-y-0 rounded-sm ${color}`} style={{ left: `${(x.t / total) * 100}%`, width: `${Math.max(0.3, (x.d / total) * 100)}%` }} />
        ))}
      </div>
    </div>
  );
}
