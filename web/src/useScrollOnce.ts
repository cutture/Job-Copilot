import { useEffect, useRef } from "react";

// How long the section is kept in view while cards above it finish loading.
const SETTLE_MS = 1000;

// Scrolls a section into view once it's ready, as a link to it asks. Cards above it that load
// later would push it down, so it's shown again as the page grows, until the person scrolls.
export function useScrollOnce(id: string, wanted: boolean, ready: boolean) {
  const done = useRef(false);
  useEffect(() => {
    if (!wanted || !ready || done.current) return;
    let moved = false;
    const show = () => {
      if (moved) return;
      done.current = true;
      document.getElementById(id)?.scrollIntoView?.();
    };
    const stop = () => (moved = true);
    const frame = requestAnimationFrame(show);
    const observer = new ResizeObserver(show);
    observer.observe(document.body);
    const settled = setTimeout(() => observer.disconnect(), SETTLE_MS);
    const intents = ["wheel", "touchmove", "keydown"];
    intents.forEach((name) => window.addEventListener(name, stop));
    return () => {
      cancelAnimationFrame(frame);
      clearTimeout(settled);
      observer.disconnect();
      intents.forEach((name) => window.removeEventListener(name, stop));
    };
  }, [id, wanted, ready]);
}
