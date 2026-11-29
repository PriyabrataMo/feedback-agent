import fs from "node:fs";
import { chromium } from "@playwright/test";
import { CLIP, DATA_DIR } from "./env";

/**
 * One real WebM (the format the widget uploads), recorded once from a canvas, for the sessions that need a
 * video to play. Kept in the gitignored .data folder, so there is no binary in the repository.
 */
export default async function globalSetup() {
  if (fs.existsSync(CLIP)) return;
  fs.mkdirSync(DATA_DIR, { recursive: true });
  const browser = await chromium.launch({ args: ["--mute-audio"] });
  try {
    const page = await browser.newPage();
    const base64 = await page.evaluate(async () => {
      const canvas = document.createElement("canvas");
      canvas.width = 320;
      canvas.height = 180;
      const ctx = canvas.getContext("2d")!;
      let frame = 0;
      const timer = setInterval(() => {
        ctx.fillStyle = `hsl(${(frame++ * 9) % 360} 70% 45%)`;
        ctx.fillRect(0, 0, 320, 180);
      }, 50);
      const recorder = new MediaRecorder(canvas.captureStream(20), {
        mimeType: "video/webm;codecs=vp8",
      });
      const chunks: Blob[] = [];
      recorder.ondataavailable = (event) => chunks.push(event.data);
      const stopped = new Promise((resolve) => (recorder.onstop = resolve));
      recorder.start();
      await new Promise((resolve) => setTimeout(resolve, 3500));
      recorder.stop();
      await stopped;
      clearInterval(timer);
      const bytes = new Uint8Array(await new Blob(chunks).arrayBuffer());
      let binary = "";
      for (const byte of bytes) binary += String.fromCharCode(byte);
      return btoa(binary);
    });
    fs.writeFileSync(CLIP, Buffer.from(base64, "base64"));
  } finally {
    await browser.close();
  }
}
