import React, { useMemo } from "react";
import {
  AbsoluteFill,
  Sequence,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { createTikTokStyleCaptions, type Caption, type TikTokPage } from "@remotion/captions";

// Words closer together than this are shown on the same "page".
const COMBINE_MS = 1200;
const HIGHLIGHT = "#FFD60A";

const Page: React.FC<{ page: TikTokPage; top: number }> = ({ page, top }) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  // Time relative to the page start, because this renders inside a Sequence.
  const nowMs = page.startMs + (frame / fps) * 1000;
  const pop = spring({ frame, fps, config: { damping: 12, stiffness: 200 } });

  return (
    <AbsoluteFill style={{ justifyContent: "flex-start", alignItems: "center" }}>
      <div
        style={{
          // Default 1340: below the centred 16:9 picture, clear of the platform UI at the bottom.
          marginTop: top,
          width: 920,
          textAlign: "center",
          fontFamily: "Arial Black, Arial, sans-serif",
          fontWeight: 900,
          fontSize: 84,
          lineHeight: 1.15,
          color: "white",
          textTransform: "uppercase",
          WebkitTextStroke: "3px black",
          paintOrder: "stroke",
          textShadow: "0 6px 18px rgba(0,0,0,0.7)",
          transform: `scale(${0.8 + 0.2 * pop})`,
          whiteSpace: "pre-wrap",
        }}
      >
        {page.tokens.map((t) => {
          const active = nowMs >= t.fromMs && nowMs < t.toMs;
          // inline-block collapses a leading space, so keep the space outside the scaled span.
          const lead = t.text.match(/^\s*/)?.[0] ?? "";
          return (
            <React.Fragment key={t.fromMs}>
              {lead}
              <span
                style={{
                  color: active ? HIGHLIGHT : "white",
                  display: "inline-block",
                  // Fixed side padding on every word so the active word's scale-up
                  // cannot cover the space next to it (and the line never reflows).
                  padding: "0 0.1em",
                  transform: active ? "scale(1.08)" : "scale(1)",
                }}
              >
                {t.text.slice(lead.length)}
              </span>
            </React.Fragment>
          );
        })}
      </div>
    </AbsoluteFill>
  );
};

export const AnimatedCaptions: React.FC<{ captions: Caption[]; top?: number }> = ({ captions, top = 1340 }) => {
  const { fps } = useVideoConfig();
  const pages = useMemo(
    () => createTikTokStyleCaptions({ captions, combineTokensWithinMilliseconds: COMBINE_MS }).pages,
    [captions],
  );

  return (
    <>
      {pages.map((page, i) => {
        const next = pages[i + 1];
        const from = Math.round((page.startMs / 1000) * fps);
        const endMs = next ? next.startMs : page.startMs + page.durationMs;
        const duration = Math.max(1, Math.round(((endMs - page.startMs) / 1000) * fps));
        return (
          <Sequence key={page.startMs} from={from} durationInFrames={duration} layout="none">
            <Page page={page} top={top} />
          </Sequence>
        );
      })}
    </>
  );
};
