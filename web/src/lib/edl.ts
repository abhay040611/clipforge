// EDL editing operations: pure functions (no React), so they're unit-tested with `node --test`.
// Times: segments are in SOURCE seconds; caption words, titles, effects, b-roll and framing keys are on the
// OUTPUT timeline (after cuts). Every segment edit re-times the caption words through the source, so captions stay
// on the words that are actually spoken.

export type Segment = { src_in: number; src_out: number };
export type Word = { t: number; d: number; text: string; emph?: boolean; speaker?: string | null };
export type Box = { x: number; y: number; w: number; h: number };
export type FramingKey = { t: number; mode: "track" | "fixed" | "fit" | "blur" | "split"; subject?: string | null; box?: Box | null };
export type Timed = { t: number; d: number };
export type Title = Timed & { text: string; style?: string };
export type Effect = Timed & { type: "punch_in" | "zoom" | "shake" | "highlight" | "flash"; scale: number };
export type BRoll = Timed & { asset_id: string; license: "user_upload" | "stock" | "generated"; license_ref?: string | null; transition?: string; layout?: string };
export type Aspect = "9:16" | "1:1" | "16:9" | "4:5";
export type EDL = {
  edl_version?: 1;
  aspect: Aspect;
  preset: string;
  source: { asset_id: string; fps: number; duration_s: number };
  segments: Segment[];
  captions: {
    enabled: boolean; template: string; font?: string | null; font_size?: number | null;
    position: { x: number; y: number }; language_mode: string; words_per_card: number; words: Word[];
  };
  framing: FramingKey[];
  broll: BRoll[];
  audio: { enhance: boolean; denoise: boolean; target_lufs: number; true_peak_db: number;
           music?: { asset_id: string; license: "user_upload" | "stock" | "generated"; gain_db: number; duck: boolean } | null };
  titles: Title[];
  effects: Effect[];
};

export const MIN_SEG = 0.1; // shortest segment the editor creates (schema minimum is 40 ms)
const r3 = (v: number) => Math.round(v * 1000) / 1000;

export function duration(segs: Segment[]): number {
  return segs.reduce((a, s) => a + (s.src_out - s.src_in), 0);
}

/** Output time -> source time. */
export function outToSrc(t: number, segs: Segment[]): number {
  let off = 0;
  for (const s of segs) {
    const len = s.src_out - s.src_in;
    if (t <= off + len) return s.src_in + Math.max(0, t - off);
    off += len;
  }
  const last = segs[segs.length - 1];
  return last ? last.src_out : 0;
}

/** Source time -> output time, or null if that moment was cut. */
export function srcToOut(src: number, segs: Segment[]): number | null {
  let off = 0;
  for (const s of segs) {
    if (src >= s.src_in - 1e-6 && src <= s.src_out + 1e-6) return off + (src - s.src_in);
    off += s.src_out - s.src_in;
  }
  return null;
}

/** Index of the segment containing output time t. */
export function segmentAt(t: number, segs: Segment[]): number {
  let off = 0;
  for (let i = 0; i < segs.length; i++) {
    const len = segs[i].src_out - segs[i].src_in;
    if (t < off + len || i === segs.length - 1) return i;
    off += len;
  }
  return 0;
}

/** Re-time words after a segment change: old output time -> source -> new output time; cut words drop out. */
export function retimeWords(words: Word[], oldSegs: Segment[], newSegs: Segment[]): Word[] {
  const out: Word[] = [];
  for (const w of words) {
    const mid = srcToOut(outToSrc(w.t + w.d / 2, oldSegs), newSegs);
    if (mid === null) continue;
    const start = srcToOut(outToSrc(w.t, oldSegs), newSegs);
    out.push({ ...w, t: r3(Math.max(0, start ?? mid - w.d / 2)), d: r3(Math.max(0.05, w.d)) });
  }
  out.sort((a, b) => a.t - b.t);
  for (let i = 0; i + 1 < out.length; i++) if (out[i].t + out[i].d > out[i + 1].t) out[i].d = r3(Math.max(0.05, out[i + 1].t - out[i].t));
  // a trim that cuts through a word keeps the word (its middle is still in) but it must end where the clip ends
  const total = duration(newSegs);
  return out
    .filter((w) => w.t < total - 0.05)
    .map((w) => (w.t + w.d > total ? { ...w, d: r3(Math.max(0.05, Math.min(w.d, total - w.t))) } : w));
}

/** Keep timed items inside the clip (drop ones that start after the end, shorten ones that run past it). */
export function clampTimed<T extends Timed>(items: T[], total: number): T[] {
  return items
    .filter((x) => x.t < total - 0.2)
    .map((x) => ({ ...x, d: r3(Math.min(x.d, total - x.t)) }))
    .filter((x) => x.d > 0.1);
}

function withSegments(edl: EDL, segs: Segment[]): EDL {
  const total = duration(segs);
  return {
    ...edl,
    segments: segs.map((s) => ({ src_in: r3(s.src_in), src_out: r3(s.src_out) })),
    captions: { ...edl.captions, words: retimeWords(edl.captions.words, edl.segments, segs) },
    titles: clampTimed(edl.titles, total),
    effects: clampTimed(edl.effects, total),
    broll: clampTimed(edl.broll, total).filter((b, i, a) => i === 0 || a[i - 1].t + a[i - 1].d <= b.t + 1e-6),
    framing: edl.framing.filter((k, i) => i === 0 || k.t < total),
  };
}

/** Trim segment i. Bounds: inside the source, never overlapping neighbours, never shorter than MIN_SEG. */
export function trimSegment(edl: EDL, i: number, patch: Partial<Segment>): EDL {
  const segs = edl.segments.map((s) => ({ ...s }));
  const s = segs[i];
  const lo = i > 0 ? segs[i - 1].src_out : 0;
  const hi = i + 1 < segs.length ? segs[i + 1].src_in : edl.source.duration_s;
  if (patch.src_in !== undefined) s.src_in = Math.min(Math.max(lo, patch.src_in), s.src_out - MIN_SEG);
  if (patch.src_out !== undefined) s.src_out = Math.max(Math.min(hi, patch.src_out), s.src_in + MIN_SEG);
  return withSegments(edl, segs);
}

/** Split the segment under output time t into two (a no-op too close to an edge). */
export function splitAt(edl: EDL, t: number): EDL {
  const i = segmentAt(t, edl.segments);
  const src = outToSrc(t, edl.segments);
  const s = edl.segments[i];
  if (src - s.src_in < MIN_SEG || s.src_out - src < MIN_SEG) return edl;
  const segs = [...edl.segments.slice(0, i), { src_in: s.src_in, src_out: src }, { src_in: src, src_out: s.src_out }, ...edl.segments.slice(i + 1)];
  return withSegments(edl, segs);
}

/** Remove segment i (the last remaining segment can't be removed). */
export function deleteSegment(edl: EDL, i: number): EDL {
  if (edl.segments.length <= 1) return edl;
  return withSegments(edl, edl.segments.filter((_, k) => k !== i));
}

/** Largest crop window of `aspect` inside the source, normalised. */
export function cropSize(srcW: number, srcH: number, aspect: Aspect): { w: number; h: number } {
  const [aw, ah] = aspect.split(":").map(Number);
  const target = aw / ah;
  return srcW / srcH > target ? { w: (srcH * target) / srcW, h: 1 } : { w: 1, h: srcW / target / srcH };
}

/** Change output format: tracked framing keeps each keyframe's centre, resized for the new aspect. */
export function setAspect(edl: EDL, aspect: Aspect, srcW: number, srcH: number): EDL {
  const { w, h } = cropSize(srcW, srcH, aspect);
  const framing = edl.framing.map((k) => {
    if (!k.box || (k.mode !== "track" && k.mode !== "fixed")) return k;
    const cx = k.box.x + k.box.w / 2, cy = k.box.y + k.box.h / 2;
    return { ...k, box: { x: r3(Math.min(Math.max(cx - w / 2, 0), 1 - w)), y: r3(Math.min(Math.max(cy - h / 2, 0), 1 - h)), w: r3(w), h: r3(h) } };
  });
  return { ...edl, aspect, framing };
}

/** Crop box at output time t (linear between keyframes, like the renderer). Null = blur/fit framing. */
export function boxAt(edl: EDL, t: number): Box | null {
  const keys = edl.framing.filter((k) => k.box && (k.mode === "track" || k.mode === "fixed"));
  if (!keys.length) return null;
  if (t <= keys[0].t) return keys[0].box!;
  for (let i = 0; i + 1 < keys.length; i++) {
    const a = keys[i], b = keys[i + 1];
    if (t < b.t) {
      const f = (t - a.t) / Math.max(1e-6, b.t - a.t);
      return { x: a.box!.x + (b.box!.x - a.box!.x) * f, y: a.box!.y + (b.box!.y - a.box!.y) * f, w: a.box!.w, h: a.box!.h };
    }
  }
  return keys[keys.length - 1].box!;
}

/** Punch-in zoom factor at output time t (same ramps as the renderer). */
export function zoomAt(edl: EDL, t: number): number {
  for (const e of edl.effects) {
    if (e.type !== "punch_in" && e.type !== "zoom") continue;
    if (t < e.t || t > e.t + e.d) continue;
    const up = Math.min(1, (t - e.t) / 0.15), down = Math.min(1, (e.t + e.d - t) / 0.2);
    return 1 + (e.scale - 1) * Math.min(up, down);
  }
  return 1;
}

/** The caption card on screen at output time t, and which word in it is active (preview). */
export function cardAt(words: Word[], perCard: number, t: number): { words: Word[]; active: number } | null {
  const cards: Word[][] = [];
  let cur: Word[] = [];
  words.forEach((w, i) => {
    cur.push(w);
    const nxt = words[i + 1];
    const endSent = /[.?!।]$/.test(w.text.trim());
    const gap = nxt ? nxt.t - (w.t + w.d) : 1;
    if (cur.length >= perCard || endSent || gap > 0.6 || !nxt) { cards.push(cur); cur = []; }
  });
  for (const c of cards) {
    const start = c[0].t, end = c[c.length - 1].t + c[c.length - 1].d;
    if (t >= start && t <= end) {
      let active = 0;
      c.forEach((w, i) => { if (t >= w.t) active = i; });
      return { words: c, active };
    }
  }
  return null;
}

export function activeAt<T extends Timed>(items: T[], t: number): T | undefined {
  return items.find((x) => t >= x.t && t <= x.t + x.d);
}

/** Undo/redo history of EDL snapshots (immutable values, so a snapshot is just a reference). */
export class History {
  private past: EDL[] = [];
  private future: EDL[] = [];
  present: EDL;
  private limit: number;
  constructor(present: EDL, limit = 200) {
    this.present = present;
    this.limit = limit;
  }
  push(next: EDL): EDL {
    if (next === this.present) return next;
    this.past.push(this.present);
    if (this.past.length > this.limit) this.past.shift();
    this.present = next;
    this.future = [];
    return next;
  }
  undo(): EDL {
    const prev = this.past.pop();
    if (prev) { this.future.push(this.present); this.present = prev; }
    return this.present;
  }
  redo(): EDL {
    const nxt = this.future.pop();
    if (nxt) { this.past.push(this.present); this.present = nxt; }
    return this.present;
  }
  get canUndo() { return this.past.length > 0; }
  get canRedo() { return this.future.length > 0; }
}
