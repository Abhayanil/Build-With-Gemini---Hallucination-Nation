import { Interactive } from "remotion";
import { Rise } from "../Rise";
import { colors, fontFamily } from "../theme";

const TitleSceneInner = ({
  kicker,
  headline,
  sub,
}: {
  readonly kicker: string;
  readonly headline: string;
  readonly sub: string;
}) => (
  <div style={{ fontFamily, color: colors.ink, padding: "0 160px", width: "100%" }}>
    <Rise>
      <div
        style={{
          fontSize: 40,
          fontWeight: 600,
          color: colors.green,
          letterSpacing: 4,
          textTransform: "uppercase",
        }}
      >
        {kicker}
      </div>
    </Rise>
    <Rise delay={0.2}>
      <div
        style={{
          fontSize: 132,
          fontWeight: 700,
          lineHeight: 1.05,
          marginTop: 28,
          maxWidth: 1500,
        }}
      >
        {headline}
      </div>
    </Rise>
    <Rise delay={0.9}>
      <div
        style={{
          fontSize: 56,
          lineHeight: 1.3,
          color: colors.muted,
          marginTop: 44,
          maxWidth: 1350,
        }}
      >
        {sub}
      </div>
    </Rise>
  </div>
);

export const TitleScene = Interactive.create({
  Component: TitleSceneInner,
  layout: "absolute-fill",
  schema: {
    ...Interactive.backgroundSchema,
    kicker: { type: "string", default: "", description: "Kicker" },
    headline: { type: "string", default: "", description: "Headline" },
    sub: { type: "string", default: "", description: "Supporting line" },
  },
});
