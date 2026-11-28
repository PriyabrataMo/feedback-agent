/**
 * Runs in the page before any of its scripts (page.addInitScript), so it must not use anything outside itself.
 *  - The widget keeps its shadow root closed. Opening it lets the tests reach the widget, and nothing else changes.
 *  - A headless browser has no screen to share and no microphone. The tab capture becomes a canvas that is
 *    drawn on, and the microphone becomes silence, both real MediaStreams, so the recorder, the masking
 *    canvas, the chunk upload and the end of the session all run for real.
 * The voice agent is the API's mock provider (no OPENAI_API_KEY), which the widget answers with a greeting.
 */
export function mockMedia() {
  const attach = Element.prototype.attachShadow;
  Element.prototype.attachShadow = function (init) {
    return attach.call(this, { ...init, mode: "open" });
  };

  navigator.mediaDevices.getDisplayMedia = async () => {
    const canvas = document.createElement("canvas");
    canvas.width = 640;
    canvas.height = 360;
    const ctx = canvas.getContext("2d")!;
    let frame = 0;
    setInterval(() => {
      ctx.fillStyle = `hsl(${(frame++ * 7) % 360} 60% 50%)`;
      ctx.fillRect(0, 0, canvas.width, canvas.height);
    }, 66);
    return canvas.captureStream(15);
  };

  navigator.mediaDevices.getUserMedia = async () => {
    const context = new AudioContext();
    return context.createMediaStreamDestination().stream;
  };
}
