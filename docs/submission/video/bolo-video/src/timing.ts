import captures from "./captures.json";
import durations from "./durations.json";

// A scene lasts as long as its narration clip plus a short pause. A live scene (one with
// a screen recording) lasts until Bolo's own voice has finished in the recording.
// durations.json is copied from ../voiceover by `npm run assets`;
// captures.json is written by capture/capture.mjs.
export const LEAD_IN = 0.3;
export const PAUSE = 0.5;
const AFTER_VOICE = 1.8;

export type SceneId = keyof typeof durations;
export type LiveId = keyof typeof captures;
const order = Object.keys(durations).sort() as SceneId[];
const isLive = (id: SceneId): id is LiveId => id in captures;

// Seconds the recording is held back so the narrator finishes before Bolo speaks.
const holdSeconds = (id: LiveId) =>
  Math.max(0, LEAD_IN + durations[id] + 0.4 - captures[id].voiceStart);

export const recordingStart = (id: LiveId, fps: number) =>
  Math.round(holdSeconds(id) * fps);

const sceneSeconds = (id: SceneId) =>
  isLive(id)
    ? holdSeconds(id) +
      Math.min(captures[id].seconds, captures[id].voiceEnd + AFTER_VOICE)
    : LEAD_IN + durations[id] + PAUSE;

export const sceneFrames = (id: SceneId, fps: number) =>
  Math.round(sceneSeconds(id) * fps);

export const sceneStart = (id: SceneId, fps: number) =>
  order
    .slice(0, order.indexOf(id))
    .reduce((sum, earlier) => sum + sceneFrames(earlier, fps), 0);

export const totalFrames = (fps: number) =>
  order.reduce((sum, id) => sum + sceneFrames(id, fps), 0);
