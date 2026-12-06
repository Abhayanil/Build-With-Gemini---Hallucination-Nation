// Records the live demo scenes from the real app with typed questions.
//
// For each scene it films the page and saves the agent's spoken answer, taken from the
// audio the server sends over the socket (raw PCM, 16-bit, mono, 24 kHz) and laid out on
// the same clock as the picture. Output: public/captures/<scene>.mp4 (silent picture),
// <scene>.mp3 (Bolo's voice), <scene>.png (first frame) and src/captures.json (timings).
//
// Needs the app running (default http://localhost:8000) and ffmpeg on the PATH.
//   node capture/capture.mjs [scene-id]
import { execFileSync } from "node:child_process";
import { existsSync, globSync, mkdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";
import puppeteer from "puppeteer-core";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const outDir = path.join(root, "public", "captures");
const APP = process.env.BOLO_URL ?? "http://localhost:8000/";
const RATE = 24000;

// Short, plain questions, so a viewer can follow each one at a glance.
const scenes = [
  { id: "03-ask", question: "Pulse-3 ki warranty kitni hai?", until: "sources" },
  { id: "05-refuse", question: "What is the price of the Pulse-24?", until: "gap" },
  { id: "06-act", question: "Raise a high priority ticket for Asha Clinic: Pulse-3 screen is flickering.", until: "confirm" },
];

const chrome = globSync(
  path.join(root, "node_modules/.remotion/chrome-headless-shell/*/*/*/chrome-headless-shell"),
)[0];
const timingsPath = path.join(root, "src", "captures.json");
const timings = existsSync(timingsPath) ? JSON.parse(readFileSync(timingsPath, "utf8")) : {};
const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));

const record = async (browser, scene) => {
  const page = await browser.newPage();
  await page.setViewport({ width: 1280, height: 800, deviceScaleFactor: 1.5 });
  const cdp = await page.createCDPSession();
  await cdp.send("Network.enable");

  let startedAt = 0; // wall clock when filming began
  let playhead = 0; // seconds: where the next audio chunk lands, as in audio-player.js
  let lastFrameAt = 0;
  const chunks = []; // {at: seconds, pcm: Buffer}
  const seen = new Set();
  cdp.on("Network.webSocketFrameReceived", ({ response }) => {
    lastFrameAt = Date.now();
    if (response.opcode === 2) {
      const pcm = Buffer.from(response.payloadData, "base64");
      const now = (Date.now() - startedAt) / 1000;
      const at = Math.max(playhead, now);
      chunks.push({ at, pcm });
      playhead = at + pcm.length / 2 / RATE;
      return;
    }
    try {
      const frame = JSON.parse(response.payloadData);
      if (frame.type === "interrupted") playhead = (Date.now() - startedAt) / 1000;
      seen.add(frame.type);
    } catch {
      // not JSON: ignore
    }
  });

  await page.goto(APP, { waitUntil: "networkidle0" });
  const webm = path.join(outDir, `${scene.id}.webm`);
  const recorder = await page.screencast({ path: webm });
  startedAt = Date.now();
  await sleep(1200);
  await page.click("#ask-input");
  await page.type("#ask-input", scene.question, { delay: 45 });
  await sleep(500);
  await page.keyboard.press("Enter");

  // Wait for the turn to end, then for the voice to finish and the socket to go quiet.
  const deadline = Date.now() + 90_000;
  while (Date.now() < deadline) {
    await sleep(250);
    const voiceDone = (Date.now() - startedAt) / 1000 > playhead + 0.3;
    const quiet = Date.now() - lastFrameAt > 2500;
    if (seen.has(scene.until) && seen.has("turn_complete") && voiceDone && quiet) break;
  }
  await sleep(1500);
  await recorder.stop();
  const seconds = (Date.now() - startedAt) / 1000;
  await page.close();

  // Picture: constant 30 fps H.264. Voice: the chunks placed on the picture's clock.
  const mp4 = path.join(outDir, `${scene.id}.mp4`);
  execFileSync("ffmpeg", [
    "-v", "error", "-y", "-i", webm, "-an", "-r", "30",
    "-c:v", "libx264", "-pix_fmt", "yuv420p", "-crf", "18", mp4,
  ]);
  rmSync(webm);
  const pcm = Buffer.alloc(Math.ceil(Math.max(seconds, playhead) * RATE) * 2);
  for (const chunk of chunks) chunk.pcm.copy(pcm, Math.round(chunk.at * RATE) * 2);
  const raw = path.join(outDir, `${scene.id}.pcm`);
  writeFileSync(raw, pcm);
  execFileSync("ffmpeg", [
    "-v", "error", "-y", "-f", "s16le", "-ar", String(RATE), "-ac", "1", "-i", raw,
    "-b:a", "96k", path.join(outDir, `${scene.id}.mp3`),
  ]);
  rmSync(raw);
  execFileSync("ffmpeg", [
    "-v", "error", "-y", "-i", mp4, "-frames:v", "1", path.join(outDir, `${scene.id}.png`),
  ]);
  timings[scene.id] = {
    seconds: Number(seconds.toFixed(2)),
    voiceStart: Number((chunks[0]?.at ?? 0).toFixed(2)),
    voiceEnd: Number(playhead.toFixed(2)),
  };
  writeFileSync(timingsPath, JSON.stringify(timings, null, 2) + "\n");
  console.log(
    `${scene.id}: ${seconds.toFixed(1)} s filmed, voice ${chunks.length} chunks ending at ` +
      `${playhead.toFixed(1)} s, frames seen: ${[...seen].join(", ")}`,
  );
};

mkdirSync(outDir, { recursive: true });
const browser = await puppeteer.launch({
  executablePath: chrome,
  args: ["--autoplay-policy=no-user-gesture-required", "--hide-scrollbars"],
});
try {
  for (const scene of scenes) {
    if (process.argv[2] && process.argv[2] !== scene.id) continue;
    await record(browser, scene);
  }
} finally {
  await browser.close();
}
