import { Audio } from "@remotion/media";
import { staticFile, Track, useVideoConfig } from "remotion";
import { DemoScene } from "./scenes/DemoScene";
import { LiveScene } from "./scenes/LiveScene";
import { NextScene } from "./scenes/NextScene";
import { NumbersScene } from "./scenes/NumbersScene";
import { TitleScene } from "./scenes/TitleScene";
import { colors } from "./theme";
import { LEAD_IN, recordingStart, sceneFrames, sceneStart } from "./timing";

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
        <LiveScene
          name="Ask"
          from={sceneStart("03-ask", fps)}
          durationInFrames={sceneFrames("03-ask", fps)}
          step="1 · Ask"
          headline="Asked in Hindi, answered in Hindi"
          capture="03-ask"
          recordingFrom={recordingStart("03-ask", fps)}
          style={sceneStyle}
        />
        <TitleScene
          name="Interrupt"
          from={sceneStart("04-interrupt", fps)}
          durationInFrames={sceneFrames("04-interrupt", fps)}
          kicker="2 · Interrupt"
          headline="Cut in at any time"
          sub="In a voice session, Bolo stops talking and listens."
          style={sceneStyle}
        />
        <LiveScene
          name="Refuse"
          from={sceneStart("05-refuse", fps)}
          durationInFrames={sceneFrames("05-refuse", fps)}
          step="3 · No guessing"
          headline="“I don’t know” beats a wrong answer"
          capture="05-refuse"
          recordingFrom={recordingStart("05-refuse", fps)}
          style={sceneStyle}
        />
        <LiveScene
          name="Act"
          from={sceneStart("06-act", fps)}
          durationInFrames={sceneFrames("06-act", fps)}
          step="4 · Act"
          headline="Raise a ticket, confirm before it is created"
          capture="06-act"
          recordingFrom={recordingStart("06-act", fps)}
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
        <NextScene
          name="What's next"
          from={sceneStart("09-next", fps)}
          durationInFrames={sceneFrames("09-next", fps)}
          style={sceneStyle}
        />
        <TitleScene
          name="Close"
          from={sceneStart("10-close", fps)}
          durationInFrames={sceneFrames("10-close", fps)}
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
          name="What's next"
          src={staticFile("voiceover/09-next.mp3")}
          from={sceneStart("09-next", fps) + lead}
        />
        <Audio
          name="Close"
          src={staticFile("voiceover/10-close.mp3")}
          from={sceneStart("10-close", fps) + lead}
        />
      </Track>
      <Track name="Bolo voice">
        <Audio
          name="Ask answer"
          src={staticFile("captures/03-ask.mp3")}
          from={sceneStart("03-ask", fps) + recordingStart("03-ask", fps)}
          durationInFrames={sceneFrames("03-ask", fps) - recordingStart("03-ask", fps)}
        />
        <Audio
          name="Refuse answer"
          src={staticFile("captures/05-refuse.mp3")}
          from={sceneStart("05-refuse", fps) + recordingStart("05-refuse", fps)}
          durationInFrames={sceneFrames("05-refuse", fps) - recordingStart("05-refuse", fps)}
        />
        <Audio
          name="Act answer"
          src={staticFile("captures/06-act.mp3")}
          from={sceneStart("06-act", fps) + recordingStart("06-act", fps)}
          durationInFrames={sceneFrames("06-act", fps) - recordingStart("06-act", fps)}
        />
      </Track>
    </>
  );
};
