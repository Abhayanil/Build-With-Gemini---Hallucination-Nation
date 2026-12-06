import { Audio } from "@remotion/media";
import { staticFile, Track, useVideoConfig } from "remotion";
import { DemoScene } from "./scenes/DemoScene";
import { NumbersScene } from "./scenes/NumbersScene";
import { TitleScene } from "./scenes/TitleScene";
import { colors } from "./theme";
import { LEAD_IN, sceneFrames, sceneStart } from "./timing";

const sceneStyle = {
  backgroundColor: colors.paper,
  justifyContent: "center",
  alignItems: "center",
} as const;

export const BoloDemo = () => {
  const { fps } = useVideoConfig();
  const lead = Math.round(LEAD_IN * fps);
  return (
    <>
      <Track name="Scenes">
        <TitleScene
          name="Problem"
          from={sceneStart("01-problem", fps)}
          durationInFrames={sceneFrames("01-problem", fps)}
          kicker="The problem"
          headline="The answer exists. Finding it is the hard part."
          sub="PDFs, tickets and chat threads, mostly in English, for teams who think in Hindi, Kannada or Tamil."
          style={sceneStyle}
        />
        <TitleScene
          name="Meet Bolo"
          from={sceneStart("02-meet-bolo", fps)}
          durationInFrames={sceneFrames("02-meet-bolo", fps)}
          kicker="Built on the Gemini Live API"
          headline="Bolo"
          sub="Ask out loud in your own language. Hear the answer in your own language."
          style={sceneStyle}
        />
        <DemoScene
          name="Ask"
          from={sceneStart("03-ask", fps)}
          durationInFrames={sceneFrames("03-ask", fps)}
          step="1 · Ask"
          headline="Asked in Hindi, answered in Hindi"
          sub="From an approved English entry, checked before it is spoken, with the source on screen."
          image="talk.png"
          style={sceneStyle}
        />
        <DemoScene
          name="Interrupt"
          from={sceneStart("04-interrupt", fps)}
          durationInFrames={sceneFrames("04-interrupt", fps)}
          step="2 · Interrupt"
          headline="Cut in at any time"
          sub="Bolo stops talking and listens."
          image="talk.png"
          style={sceneStyle}
        />
        <DemoScene
          name="Refuse"
          from={sceneStart("05-refuse", fps)}
          durationInFrames={sceneFrames("05-refuse", fps)}
          step="3 · No guessing"
          headline="“I don’t know” beats a wrong answer"
          sub="Questions it cannot answer are logged as content gaps."
          image="talk.png"
          style={sceneStyle}
        />
        <DemoScene
          name="Act"
          from={sceneStart("06-act", fps)}
          durationInFrames={sceneFrames("06-act", fps)}
          step="4 · Act"
          headline="Raise a ticket by voice"
          sub="Bolo reads the details back. Nothing is created until you say yes."
          image="talk.png"
          style={sceneStyle}
        />
        <DemoScene
          name="Knowledge"
          from={sceneStart("07-knowledge", fps)}
          durationInFrames={sceneFrames("07-knowledge", fps)}
          step="5 · Keep it current"
          headline="Upload a document, review a pull request"
          sub="Draft entries go live only after a person approves them."
          image="intake.png"
          style={sceneStyle}
        />
        <NumbersScene
          name="Numbers"
          from={sceneStart("08-numbers", fps)}
          durationInFrames={sceneFrames("08-numbers", fps)}
          style={sceneStyle}
        />
        <TitleScene
          name="Close"
          from={sceneStart("09-close", fps)}
          durationInFrames={sceneFrames("09-close", fps)}
          kicker="Voice-to-voice knowledge and decision agent"
          headline="Bolo. Just ask."
          sub=""
          style={sceneStyle}
        />
      </Track>
      <Track name="Narration">
        <Audio
          name="Problem"
          src={staticFile("voiceover/01-problem.mp3")}
          from={sceneStart("01-problem", fps) + lead}
        />
        <Audio
          name="Meet Bolo"
          src={staticFile("voiceover/02-meet-bolo.mp3")}
          from={sceneStart("02-meet-bolo", fps) + lead}
        />
        <Audio
          name="Ask"
          src={staticFile("voiceover/03-ask.mp3")}
          from={sceneStart("03-ask", fps) + lead}
        />
        <Audio
          name="Interrupt"
          src={staticFile("voiceover/04-interrupt.mp3")}
          from={sceneStart("04-interrupt", fps) + lead}
        />
        <Audio
          name="Refuse"
          src={staticFile("voiceover/05-refuse.mp3")}
          from={sceneStart("05-refuse", fps) + lead}
        />
        <Audio
          name="Act"
          src={staticFile("voiceover/06-act.mp3")}
          from={sceneStart("06-act", fps) + lead}
        />
        <Audio
          name="Knowledge"
          src={staticFile("voiceover/07-knowledge.mp3")}
          from={sceneStart("07-knowledge", fps) + lead}
        />
        <Audio
          name="Numbers"
          src={staticFile("voiceover/08-numbers.mp3")}
          from={sceneStart("08-numbers", fps) + lead}
        />
        <Audio
          name="Close"
          src={staticFile("voiceover/09-close.mp3")}
          from={sceneStart("09-close", fps) + lead}
        />
      </Track>
    </>
  );
};
