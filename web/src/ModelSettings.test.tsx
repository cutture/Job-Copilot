import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { ModelSettings } from "./ModelSettings";
import { fakeApi } from "./test/fakeApi";

const free = {
  mode: "free",
  note: "No Anthropic key is set, so free models that don't train on your data are in use.",
  groq_zdr_confirmed: false,
  personal_work_waits: true,
};

// The settings as loaded, and as a tick of the Zero Data Retention box saves them.
function routes(body: object) {
  return {
    "GET /api/model-settings": body,
    "PUT /api/model-settings/groq-zdr": { ...body, groq_zdr_confirmed: true, personal_work_waits: false },
  };
}

describe("ModelSettings", () => {
  it("says why free models are in use and that personal work waits until a free model is set up", async () => {
    fakeApi(routes(free));
    render(<ModelSettings />);

    expect(await screen.findByText(/No Anthropic key is set/)).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("wait");
  });

  it("confirms Groq's Zero Data Retention with a checkbox that starts unticked", async () => {
    const { calls } = fakeApi(routes(free));
    render(<ModelSettings />);

    const box = (await screen.findByRole("checkbox", { name: /Zero Data Retention/ })) as HTMLInputElement;
    expect(box.checked).toBe(false);
    fireEvent.click(box);

    expect(await screen.findByRole("checkbox", { checked: true })).toBeTruthy();
    expect(calls.at(-1)).toEqual({ method: "PUT", url: "/api/model-settings/groq-zdr", body: { confirmed: true } });
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("can't be ticked again while the last tick is being saved", async () => {
    let answer: (settings: object) => void = () => {};
    const api = fakeApi(routes(free));
    api.set("PUT /api/model-settings/groq-zdr", () => new Promise<object>((resolve) => (answer = resolve)));
    render(<ModelSettings />);

    const box = (await screen.findByRole("checkbox", { name: /Zero Data Retention/ })) as HTMLInputElement;
    fireEvent.click(box);

    await vi.waitFor(() => expect(box.disabled).toBe(true));
    answer({ ...free, groq_zdr_confirmed: true, personal_work_waits: false });
    await vi.waitFor(() => expect(box.disabled).toBe(false));
  });

  it("shows the Zero Data Retention pill only while the box is ticked", async () => {
    fakeApi(routes(free));
    render(<ModelSettings />);

    const box = await screen.findByRole("checkbox", { name: /Zero Data Retention/ });
    expect(screen.queryByText("Groq Zero Data Retention on")).toBeNull();
    fireEvent.click(box);
    expect((await screen.findByText("Groq Zero Data Retention on")).className).toBe("pill pill-green");
  });

  it("still shows what it holds when the settings can't be loaded", async () => {
    fakeApi({ "GET /api/model-settings": new Response("{}", { status: 500 }) });
    render(
      <ModelSettings>
        <p>Each step's model</p>
      </ModelSettings>,
    );

    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.getByText("Each step's model")).toBeTruthy();
  });

  it("says paid models are in use when there is a key with credit", async () => {
    fakeApi(routes({ ...free, mode: "paid", note: null, personal_work_waits: false }));
    render(<ModelSettings />);

    expect(await screen.findByText(/Claude Haiku is in use/)).toBeTruthy();
  });

  it("links each provider's data policy", async () => {
    fakeApi(routes(free));
    render(<ModelSettings />);

    for (const name of [/Anthropic's data policy/, /Groq's data controls/, /Cloudflare's data policy/]) {
      expect((await screen.findByRole("link", { name })).getAttribute("href")).toMatch(/^https:\/\//);
    }
  });
});
