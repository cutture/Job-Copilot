import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { useScrollOnce } from "./useScrollOnce";
import { watchScrolls } from "./test/scrolls";

// The page growing, as a card above the section finishes loading.
let grow = () => {};
const nextFrame = () => act(() => new Promise((resolve) => requestAnimationFrame(resolve)));

beforeEach(() => {
  document.body.innerHTML = '<section id="card"></section>';
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: () => void) {
        grow = callback;
      }
      observe() {}
      disconnect() {
        grow = () => {};
      }
    },
  );
});

describe("useScrollOnce", () => {
  it("scrolls to the section once it's ready, and only once", async () => {
    const scrolled = watchScrolls();
    const { rerender } = renderHook(({ ready }) => useScrollOnce("card", true, ready), { initialProps: { ready: false } });
    await nextFrame();
    expect(scrolled).toEqual([]);

    rerender({ ready: true });
    await nextFrame();
    rerender({ ready: true });
    await nextFrame();
    expect(scrolled).toEqual(["card"]);
  });

  it("stays where it is when the section wasn't asked for", async () => {
    const scrolled = watchScrolls();
    renderHook(() => useScrollOnce("card", false, true));
    await nextFrame();
    expect(scrolled).toEqual([]);
  });

  it("shows the section again as the page grows, until the person scrolls", async () => {
    const scrolled = watchScrolls();
    renderHook(() => useScrollOnce("card", true, true));
    await nextFrame();

    act(() => grow());
    expect(scrolled).toEqual(["card", "card"]);

    window.dispatchEvent(new Event("wheel"));
    act(() => grow());
    expect(scrolled).toEqual(["card", "card"]);
  });
});
