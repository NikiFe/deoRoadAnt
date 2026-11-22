/**
 * The map draws on animation frames. Some embedded browsers and screen-capture windows stop delivering them
 * (a page reloaded in the same tab never gets a frame), and the map then stays blank. If no frame arrives
 * within a quarter of a second, fall back to a timer at 60 frames per second.
 */
export async function ensureAnimationFrames(wait = 250): Promise<boolean> {
  const ok = await new Promise<boolean>((resolve) => {
    const t = window.setTimeout(() => resolve(false), wait);
    window.requestAnimationFrame(() => {
      window.clearTimeout(t);
      resolve(true);
    });
  });
  if (!ok) {
    window.requestAnimationFrame = (cb: FrameRequestCallback) => window.setTimeout(() => cb(performance.now()), 16);
    window.cancelAnimationFrame = (id: number) => window.clearTimeout(id);
  }
  return ok;
}
