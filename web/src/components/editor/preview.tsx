"use client";
// Live preview of the EDL in the browser: plays the source through the cut list (skipping removed parts), crops to
// the framing box, applies punch-ins, and draws captions/titles. The export is rendered by ffmpeg on the server;
// this preview is a close approximation (fonts and b-roll footage are shown approximately).
import { useEffect, useRef, useState } from "react";
import { activeAt, boxAt, cardAt, duration, outToSrc, srcToOut, zoomAt, type EDL } from "@/lib/edl";

export const OUTPUT: Record<string, [number, number]> = { "9:16": [1080, 1920], "1:1": [1080, 1080], "16:9": [1920, 1080], "4:5": [1080, 1350] };
export const TEMPLATE_SIZE: Record<string, number> = { bold_pop: 0.052, clean_subtitle: 0.036, karaoke: 0.042, boxed: 0.042, minimal: 0.034 };

type Props = {
  edl: EDL; src: string | null; srcW: number; srcH: number; t: number; playing: boolean;
  onTime: (t: number) => void; onEnd: () => void; onSrcError: () => void; brollNames: Record<string, string>;
};

export function Preview({ edl, src, srcW, srcH, t, playing, onTime, onEnd, onSrcError, brollNames }: Props) {
  const video = useRef<HTMLVideoElement>(null);
  const box = useRef<HTMLDivElement>(null);
  const [wc, setWc] = useState(320);
  const reported = useRef(-1);
  const [W, H] = OUTPUT[edl.aspect];
  const total = duration(edl.segments);

  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(([e]) => setWc(e.contentRect.width));
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  // external seek (timeline click, segment edit) while not playing
  useEffect(() => {
    const v = video.current;
    if (!v || playing || Math.abs(t - reported.current) < 1e-3) return;
    const want = outToSrc(t, edl.segments);
    if (Math.abs(v.currentTime - want) > 0.03) v.currentTime = want;
  }, [t, playing, edl.segments]);

  // playback through the cut list
  useEffect(() => {
    const v = video.current;
    if (!v) return;
    if (!playing) { v.pause(); return; }
    if (t >= total - 0.05) v.currentTime = outToSrc(0, edl.segments);
    else v.currentTime = outToSrc(t, edl.segments);
    v.play().catch(() => onEnd());
    let raf = 0;
    const tick = () => {
      const s = v.currentTime;
      let out = srcToOut(s, edl.segments);
      const seg = edl.segments.find((x) => s >= x.src_in - 1e-3 && s < x.src_out - 0.02);
      if (out === null || !seg) {
        const next = edl.segments.find((x) => x.src_in > s + 1e-3);
        if (!next) { onEnd(); return; }
        v.currentTime = next.src_in; // jump over the cut
        out = srcToOut(next.src_in, edl.segments);
      }
      if (out !== null) { reported.current = out; onTime(out); }
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing, edl.segments]); // eslint-disable-line react-hooks/exhaustive-deps

  const hc = (wc * H) / W;
  const k = boxAt(edl, t);
  const zoom = zoomAt(edl, t);
  const scale = k ? wc / (k.w * srcW) : 1;
  const cap = edl.captions;
  const card = cap.enabled ? cardAt(cap.words, cap.words_per_card, t) : null;
  const fs = ((cap.font_size ?? (TEMPLATE_SIZE[cap.template] ?? 0.04) * H) * hc) / H;
  const title = activeAt(edl.titles, t);
  const broll = activeAt(edl.broll, t);
  const tpl = cap.template;

  return (
    <div ref={box} className="relative mx-auto w-full overflow-hidden rounded-xl border border-border bg-black"
      style={{ aspectRatio: `${W} / ${H}`, maxWidth: edl.aspect === "16:9" ? "100%" : `${(60 * W) / H}vh` }} data-testid="preview">
      <div className="absolute inset-0" style={{ transform: `scale(${zoom})`, transformOrigin: "50% 50%" }}>
        <video
          ref={video}
          src={src || undefined}
          muted={false}
          playsInline
          preload="auto"
          onError={onSrcError}
          className={k ? "absolute max-w-none" : "absolute inset-0 h-full w-full object-contain"}
          style={k ? { width: srcW * scale, height: srcH * scale, left: -k.x * srcW * scale, top: -k.y * srcH * scale } : undefined}
        />
      </div>
      {!k && <div className="pointer-events-none absolute bottom-2 left-2 rounded bg-black/60 px-1.5 py-0.5 text-[10px] text-muted">blurred fill in export</div>}
      {broll && (
        <div className="absolute inset-0 grid place-items-center bg-info/20 text-center text-xs text-info backdrop-blur-sm">
          B-roll: {brollNames[broll.asset_id] || "clip"}<br /><span className="text-faint">(footage shown in export)</span>
        </div>
      )}
      {title && (
        <div className="absolute inset-x-[7%] top-[10%] rounded bg-black/60 px-3 py-2 text-center font-bold text-white" style={{ fontSize: hc * 0.04 }}>
          {title.text}
        </div>
      )}
      {card && (
        <div className="pointer-events-none absolute inset-x-[8%] text-center leading-tight" data-testid="preview-caption"
          style={{ top: `${cap.position.y * 100}%`, transform: "translateY(-100%)", fontSize: fs }}>
          <span className={tpl === "clean_subtitle" || tpl === "boxed" ? "rounded bg-black/70 px-2 py-1" : ""}>
            {card.words.map((w, i) => {
              const active = i === card.active;
              const lit = tpl === "karaoke" ? i <= card.active : active && tpl === "bold_pop";
              let text = w.text;
              if (tpl === "bold_pop" || tpl === "boxed") text = text.toUpperCase();
              if (tpl === "minimal") text = text.toLowerCase();
              return (
                <span key={i} className="mx-[0.12em] inline-block"
                  style={{
                    fontWeight: tpl === "minimal" || tpl === "clean_subtitle" ? 600 : 900,
                    color: lit ? "#ffe600" : w.emph ? "#ffd755" : "#fff",
                    transform: active && tpl === "bold_pop" ? "scale(1.12)" : undefined,
                    textShadow: tpl === "bold_pop" || tpl === "karaoke" ? "0 0 3px #000, 0 2px 0 #000, 2px 0 0 #000, -2px 0 0 #000, 0 -2px 0 #000" : "0 1px 2px #000",
                  }}>
                  {text}
                </span>
              );
            })}
          </span>
        </div>
      )}
    </div>
  );
}
