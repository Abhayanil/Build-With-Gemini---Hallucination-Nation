import { Interactive } from "remotion";
import { Rise } from "../Rise";
import { colors, fontFamily } from "../theme";

const Tile = ({ value, label }: { readonly value: string; readonly label: string }) => (
  <div
    style={{
      height: 400,
      boxSizing: "border-box",
      backgroundColor: colors.card,
      border: `2px solid ${colors.line}`,
      borderRadius: 28,
      padding: "44px 40px",
    }}
  >
    <div style={{ fontSize: 104, fontWeight: 700, color: colors.green, lineHeight: 1 }}>
      {value}
    </div>
    <div style={{ fontSize: 42, lineHeight: 1.25, color: colors.ink, marginTop: 26 }}>
      {label}
    </div>
  </div>
);

// Figures from scripts/run_eval.py on evals/questions.yaml, run 6 December 2026.
const NumbersSceneInner = () => (
  <div style={{ fontFamily, color: colors.ink, padding: "0 110px", width: "100%" }}>
    <Rise>
      <div style={{ fontSize: 92, fontWeight: 700 }}>Measured, not claimed</div>
    </Rise>
    <Rise delay={0.2}>
      <div style={{ fontSize: 46, color: colors.muted, marginTop: 14 }}>
        Cloud Run · Vertex AI · Firestore
      </div>
    </Rise>
    <div style={{ display: "flex", gap: 46, marginTop: 64 }}>
      <Rise delay={3.4} style={{ flex: 1 }}>
        <Tile value="36/39" label="questions answered correctly" />
      </Rise>
      <Rise delay={7.2} style={{ flex: 1 }}>
        <Tile value="7/7" label="out-of-scope questions refused" />
      </Rise>
      <Rise delay={10} style={{ flex: 1 }}>
        <Tile value="0" label="wrong answers" />
      </Rise>
      <Rise delay={12} style={{ flex: 1 }}>
        <Tile value="2.0 s" label="median lookup time" />
      </Rise>
    </div>
  </div>
);

export const NumbersScene = Interactive.create({
  Component: NumbersSceneInner,
  layout: "absolute-fill",
  schema: { ...Interactive.backgroundSchema },
});
