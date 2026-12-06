import durations from "./durations.json";

// Each scene lasts as long as its narration clip plus a short pause.
// durations.json is copied from ../voiceover by `npm run assets`.
export const LEAD_IN = 0.3;
export const PAUSE = 0.5;

export type SceneId = keyof typeof durations;
const order = Object.keys(durations).sort() as SceneId[];

export const sceneFrames = (id: SceneId, fps: number) =>
  Math.round((LEAD_IN + durations[id] + PAUSE) * fps);

export const sceneStart = (id: SceneId, fps: number) =>
  order
    .slice(0, order.indexOf(id))
    .reduce((sum, earlier) => sum + sceneFrames(earlier, fps), 0);

export const totalFrames = (fps: number) =>
  order.reduce((sum, id) => sum + sceneFrames(id, fps), 0);
