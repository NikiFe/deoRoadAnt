import { useCallback, useEffect, useRef, useState } from "react";

/**
 * For a card that scrolls inside itself: whether more content waits below, and a way to show it.
 * `deps` are whatever changes the card's content.
 */
export function useScrollMore<T extends HTMLElement>(deps: unknown[]) {
  const ref = useRef<T>(null);
  const [more, setMore] = useState(false);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const check = () => setMore(el.scrollHeight - el.clientHeight - el.scrollTop > 4);
    check();
    el.addEventListener("scroll", check, { passive: true });
    // re-measure once layout has settled after any size change of the card or its content
    const ro = new ResizeObserver(() => requestAnimationFrame(check));
    ro.observe(el);
    for (const c of Array.from(el.children)) ro.observe(c);
    return () => {
      el.removeEventListener("scroll", check);
      ro.disconnect();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps);
  const down = useCallback(() => {
    const el = ref.current;
    if (el) el.scrollBy({ top: el.clientHeight * 0.7, behavior: "smooth" });
  }, []);
  return { ref, more, down };
}
