import type React from "react";
import { Easing, interpolate, useCurrentFrame, useVideoConfig } from "remotion";

// Fades and lifts its children in, starting `delay` seconds into the scene.
export const Rise = ({
  delay = 0,
  children,
  style,
}: {
  readonly delay?: number;
  readonly children: React.ReactNode;
  readonly style?: React.CSSProperties;
}) => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  return (
    <div
      style={{
        ...style,
        opacity: interpolate(frame, [delay * fps, (delay + 0.5) * fps], [0, 1], {
          extrapolateLeft: "clamp",
          extrapolateRight: "clamp",
        }),
        translate: interpolate(
          frame,
          [delay * fps, (delay + 0.7) * fps],
          ["0px 36px", "0px 0px"],
          {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.bezier(0.16, 1, 0.3, 1),
          },
        ),
      }}
    >
      {children}
    </div>
  );
};
