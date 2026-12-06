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

Scenes 3 to 7 show a still screenshot where a screen recording of the live app should go.
To use a recording, put it in `public/` and swap the `Img` in `src/scenes/DemoScene.tsx`
for a `Video` from `@remotion/media`.
