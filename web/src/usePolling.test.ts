import { renderHook } from "@testing-library/react";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { REFRESH_MS, usePolling } from "./usePolling";

beforeEach(() => vi.useFakeTimers());
afterEach(() => vi.useRealTimers());

const tick = () => vi.advanceTimersByTimeAsync(REFRESH_MS);

it("refreshes only while work is under way", async () => {
  const refresh = vi.fn(async () => {});
  const { rerender } = renderHook(({ active }) => usePolling(active, refresh), { initialProps: { active: false } });
  await tick();
  expect(refresh).not.toHaveBeenCalled();

  rerender({ active: true });
  await tick();
  await tick();
  expect(refresh).toHaveBeenCalledTimes(2);

  rerender({ active: false });
  await tick();
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("never starts a refresh while the previous one is still running", async () => {
  let finish = () => {};
  const refresh = vi.fn(() => new Promise<void>((resolve) => (finish = resolve)));
  renderHook(() => usePolling(true, refresh));

  await tick();
  await tick();
  await tick();
  expect(refresh).toHaveBeenCalledTimes(1);

  finish();
  await tick();
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("keeps going after a failed refresh", async () => {
  const refresh = vi.fn(async () => {
    throw new Error("unreachable");
  });
  renderHook(() => usePolling(true, refresh));
  await tick();
  await tick();
  expect(refresh).toHaveBeenCalledTimes(2);
});

it("stops when the screen closes", async () => {
  const refresh = vi.fn(async () => {});
  const { unmount } = renderHook(() => usePolling(true, refresh));
  await tick();
  unmount();
  await tick();
  expect(refresh).toHaveBeenCalledTimes(1);
});

it("uses the latest refresh without restarting the clock", async () => {
  const first = vi.fn(async () => {});
  const second = vi.fn(async () => {});
  const { rerender } = renderHook(({ refresh }) => usePolling(true, refresh), { initialProps: { refresh: first } });
  await vi.advanceTimersByTimeAsync(REFRESH_MS / 2);
  rerender({ refresh: second });
  await vi.advanceTimersByTimeAsync(REFRESH_MS / 2);
  expect(first).not.toHaveBeenCalled();
  expect(second).toHaveBeenCalledTimes(1);
});
