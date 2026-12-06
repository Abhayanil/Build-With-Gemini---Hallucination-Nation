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
        <Column title="Not built yet">
          <Item>A real ticketing system (mock today)</Item>
          <Item>Returns and consumables reorder workflows</Item>
          <Item>Sending the queued customer messages</Item>
        </Column>
      </Rise>
      <Rise delay={8.2} style={{ flex: 1 }}>
        <Column title="Next">
          <Item>Pilot with a field team, measure time saved per lookup</Item>
          <Item>Measure the cost per resolved query</Item>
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
