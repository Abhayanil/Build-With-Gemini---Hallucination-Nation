import { Video } from "@remotion/media";
import { Img, Interactive, staticFile } from "remotion";
import { Rise } from "../Rise";
import { colors, fontFamily } from "../theme";

// A screen recording of the real app (capture/capture.mjs), shown large under a caption.
// The recording's first frame is held until the recording starts.
const LiveSceneInner = ({
  step,
  headline,
  capture,
  recordingFrom,
}: {
  readonly step: string;
  readonly headline: string;
  readonly capture: string;
  readonly recordingFrom: number;
}) => (
  <div
    style={{
      fontFamily,
      color: colors.ink,
      display: "flex",
      flexDirection: "column",
      alignItems: "center",
      gap: 26,
    }}
  >
    <Rise>
      <div style={{ display: "flex", alignItems: "center", gap: 30 }}>
        <div
          style={{
            fontSize: 36,
            fontWeight: 600,
            color: colors.green,
            backgroundColor: colors.mint,
            borderRadius: 999,
            padding: "10px 30px",
          }}
        >
          {step}
        </div>
        <div style={{ fontSize: 60, fontWeight: 700 }}>{headline}</div>
      </div>
    </Rise>
    <div
      style={{
        position: "relative",
        width: 1392,
        height: 870,
        borderRadius: 28,
        overflow: "hidden",
        border: `2px solid ${colors.line}`,
        boxShadow: "0 40px 90px rgba(24, 33, 28, 0.18)",
        backgroundColor: colors.paper,
      }}
    >
      <Img
        src={staticFile(`captures/${capture}.png`)}
        style={{ position: "absolute", width: "100%", height: "100%" }}
      />
      <Video
        src={staticFile(`captures/${capture}.mp4`)}
        from={recordingFrom}
        muted
        style={{ position: "absolute", width: "100%", height: "100%" }}
      />
    </div>
  </div>
);

export const LiveScene = Interactive.create({
  Component: LiveSceneInner,
  layout: "absolute-fill",
  schema: {
    ...Interactive.backgroundSchema,
    step: { type: "string", default: "", description: "Step label" },
    headline: { type: "string", default: "", description: "Headline" },
    capture: { type: "string", default: "03-ask", description: "Recording in public/captures" },
    recordingFrom: {
      type: "number",
      default: 0,
      description: "Frame the recording starts",
      hiddenFromList: false,
    },
  },
});
