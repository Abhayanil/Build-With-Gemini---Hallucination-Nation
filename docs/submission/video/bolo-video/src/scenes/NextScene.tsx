import type React from "react";
import { Interactive } from "remotion";
import { Rise } from "../Rise";
import { colors, fontFamily } from "../theme";

const Column = ({
  title,
  children,
}: {
  readonly title: string;
  readonly children: React.ReactNode;
}) => (
  <div
    style={{
      height: 560,
      boxSizing: "border-box",
      backgroundColor: colors.card,
      border: `2px solid ${colors.line}`,
      borderRadius: 28,
      padding: "44px 48px",
    }}
  >
    <div
      style={{
        fontSize: 40,
        fontWeight: 600,
        color: colors.green,
        letterSpacing: 3,
        textTransform: "uppercase",
      }}
    >
      {title}
    </div>
    {children}
  </div>
);

const Item = ({ children }: { readonly children: React.ReactNode }) => (
  <div style={{ fontSize: 44, lineHeight: 1.25, marginTop: 34 }}>{children}</div>
);

// From the deck's "Impact and next steps" slide.
const NextSceneInner = () => (
  <div style={{ fontFamily, color: colors.ink, padding: "0 110px", width: "100%" }}>
    <Rise>
      <div style={{ fontSize: 92, fontWeight: 700 }}>Scope today, and what comes next</div>
    </Rise>
    <div style={{ display: "flex", gap: 46, marginTop: 56 }}>
      <Rise delay={0.6} style={{ flex: 1 }}>
        <Column title="Future scope">
          <Item>Real ticketing, stock, courier and SMS systems (mocks today)</Item>
          <Item>Sign-in and per-user access</Item>
          <Item>A move to the Agent Development Kit</Item>
        </Column>
      </Rise>
      <Rise delay={9.1} style={{ flex: 1 }}>
        <Column title="Next">
          <Item>Pilot with a field team, measure time saved per lookup</Item>
          <Item>Cut the cost per question, measure spoken sessions</Item>
          <Item>Grow the knowledge base from logged content gaps</Item>
        </Column>
      </Rise>
    </div>
  </div>
);

export const NextScene = Interactive.create({
  Component: NextSceneInner,
  layout: "absolute-fill",
  schema: { ...Interactive.backgroundSchema },
});
