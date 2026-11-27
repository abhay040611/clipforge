import React from "react";
import { Composition } from "remotion";
import { Vertical, type VerticalProps } from "./Vertical";

const FPS = 30;

// Placeholder props so the Studio opens; the pipeline always passes --props.
const defaultProps: VerticalProps = {
  src: "input.mp4",
  durationSec: 5,
  layout: "blur",
  captions: [],
};

export const RemotionRoot: React.FC = () => (
  <Composition
    id="Vertical"
    component={Vertical}
    fps={FPS}
    width={1080}
    height={1920}
    durationInFrames={5 * FPS}
    defaultProps={defaultProps}
    calculateMetadata={({ props }) => ({
      durationInFrames: Math.max(1, Math.round(props.durationSec * FPS)),
    })}
  />
);
