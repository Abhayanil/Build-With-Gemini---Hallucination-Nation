import {
  Easing,
  Img,
  Interactive,
  interpolate,
  staticFile,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";
import { Rise } from "../Rise";
import { colors, fontFamily } from "../theme";

// The screenshot stands in for a screen recording of the live app.
const Screen = ({ image }: { readonly image: string }) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  return (
    <div
      style={{
        width: 1040,
        height: 650,
        borderRadius: 28,
        overflow: "hidden",
        border: `2px solid ${colors.line}`,
        boxShadow: "0 40px 90px rgba(24, 33, 28, 0.18)",
        backgroundColor: colors.paper,
      }}
    >
      <Img
        src={staticFile(image)}
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          scale: interpolate(frame, [0, durationInFrames], [1, 1.06], {
            extrapolateLeft: "clamp",
            extrapolateRight: "clamp",
            easing: Easing.linear,
            output: "perceptual-scale",
          }),
        }}
      />
    </div>
  );
};

const DemoSceneInner = ({
  step,
  headline,
  sub,
  image,
}: {
  readonly step: string;
  readonly headline: string;
  readonly sub: string;
  readonly image: string;
}) => (
  <div
    style={{
      fontFamily,
      color: colors.ink,
      display: "flex",
      alignItems: "center",
      gap: 80,
      padding: "0 110px",
      width: "100%",
    }}
  >
    <div style={{ flex: 1 }}>
      <Rise>
        <div
          style={{
            display: "inline-block",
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
      </Rise>
      <Rise delay={0.2}>
        <div style={{ fontSize: 92, fontWeight: 700, lineHeight: 1.08, marginTop: 30 }}>
          {headline}
        </div>
      </Rise>
      <Rise delay={0.9}>
        <div style={{ fontSize: 46, lineHeight: 1.3, color: colors.muted, marginTop: 34 }}>
          {sub}
        </div>
      </Rise>
    </div>
    <Rise delay={0.4}>
      <Screen image={image} />
    </Rise>
  </div>
);

export const DemoScene = Interactive.create({
  Component: DemoSceneInner,
  layout: "absolute-fill",
  schema: {
    ...Interactive.backgroundSchema,
    step: { type: "string", default: "", description: "Step label" },
    headline: { type: "string", default: "", description: "Headline" },
    sub: { type: "string", default: "", description: "Supporting line" },
    image: { type: "string", default: "talk.png", description: "Screenshot in public/" },
  },
});
