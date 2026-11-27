import React from "react";
import { AbsoluteFill, OffthreadVideo, staticFile } from "remotion";
import type { Caption } from "@remotion/captions";
import { AnimatedCaptions } from "./AnimatedCaptions";

export type VerticalProps = {
  /** File name inside remotion/public/ (the pipeline copies the cut clip there). */
  src: string;
  durationSec: number;
  /** "blur": whole 16:9 frame over a blurred fill. "crop": centre-crop to fill 9:16. */
  layout: "blur" | "crop";
  captions: Caption[];
  /** Top of the caption block in px (1920-tall frame). */
  captionY?: number;
};

export const Vertical: React.FC<VerticalProps> = ({ src, layout, captions, captionY }) => {
  const video = staticFile(src);

  return (
    <AbsoluteFill style={{ backgroundColor: "black" }}>
      {layout === "crop" ? (
        <OffthreadVideo src={video} style={{ width: "100%", height: "100%", objectFit: "cover" }} />
      ) : (
        <>
          <OffthreadVideo
            src={video}
            muted
            style={{
              width: "100%",
              height: "100%",
              objectFit: "cover",
              filter: "blur(40px) brightness(0.55)",
              transform: "scale(1.15)",
            }}
          />
          <AbsoluteFill style={{ justifyContent: "center" }}>
            <OffthreadVideo src={video} style={{ width: "100%", objectFit: "contain" }} />
          </AbsoluteFill>
        </>
      )}
      <AnimatedCaptions captions={captions} top={captionY} />
    </AbsoluteFill>
  );
};
