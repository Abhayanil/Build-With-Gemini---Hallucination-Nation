# Bolo demo video

A Remotion project that builds the demo video from the narration clips in `../voiceover`.
Each scene lasts as long as its clip, so regenerating the narration retimes the video.

```bash
npm install
npm run dev      # preview in Remotion Studio
npm run render   # writes out/bolo-demo.mp4
```

`npm run assets` (run by both commands) copies the clips, `durations.json` and the two
deck screenshots into this project. Those copies are not committed.

## Live scenes

Scenes 3, 5 and 6 are screen recordings of the real app answering typed questions, with
Bolo's own voice taken from the audio the server sends. To film them again, start the app
(`uv run uvicorn --app-dir src voice_agent.app:app --port 8000` from the repo root) and run:

```bash
node capture/capture.mjs            # all three, or pass one scene id such as 06-act
```

It writes `public/captures/` and `src/captures.json`, which are committed. The ticket scene
stops at the confirmation card, so nothing is saved. Answers differ a little on every run.

Not filmed: interrupting Bolo (scene 4 is a title card, since it needs a real voice
session) and uploading a document (scene 7 is a still screenshot of the Knowledge page).
