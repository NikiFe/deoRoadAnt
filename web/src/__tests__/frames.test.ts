// @vitest-environment happy-dom
import { afterEach, describe, expect, it, vi } from "vitest";
import { ensureAnimationFrames } from "../frames";

const native = window.requestAnimationFrame;

afterEach(() => {
  window.requestAnimationFrame = native;
});

describe("animation frame fallback", () => {
  it("keeps the browser's frames when they arrive", async () => {
    const raf = vi.fn((cb: FrameRequestCallback) => window.setTimeout(() => cb(performance.now()), 1));
    window.requestAnimationFrame = raf;
    expect(await ensureAnimationFrames(100)).toBe(true);
    expect(window.requestAnimationFrame).toBe(raf);
  });

  it("switches to a timer when no frame comes", async () => {
    window.requestAnimationFrame = () => 0; // a stalled browser never calls back
    expect(await ensureAnimationFrames(20)).toBe(false);
    const t = await new Promise<number>((resolve) => window.requestAnimationFrame(resolve));
    expect(typeof t).toBe("number");
  });
});
