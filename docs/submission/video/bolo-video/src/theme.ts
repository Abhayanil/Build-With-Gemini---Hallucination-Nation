import { loadFont } from "@remotion/google-fonts/AnekLatin";

export const { fontFamily } = loadFont("normal", {
  weights: ["400", "600", "700"],
  subsets: ["latin"],
});

// Colours taken from the Bolo web app.
export const colors = {
  paper: "#f4f1e8",
  card: "#fdfcf6",
  line: "#dedac9",
  ink: "#18211c",
  muted: "#5d6660",
  green: "#0b6b56",
  mint: "#d9ebe4",
};
