/** @vitest-environment-options { "url": "https://job-boards.greenhouse.io/examplelabs/jobs/4001" } */
// The extension's fill code, run on invented Greenhouse-like forms. It lives in ../../extension
// and is plain JavaScript, loaded here as Chrome loads it.
import { afterEach, describe, expect, it, vi } from "vitest";
import "../../extension/fill.js";

type Entry = { name?: string | null; label: string; value: string };
type Report = { filled: string[]; left: { label: string; reason: string }[] };
const { fill, greenhouseJobId } = (
  globalThis as unknown as {
    JobCopilotFill: {
      fill: (doc: Document, plan: Entry[], wait?: number) => Promise<Report>;
      greenhouseJobId: (location: { href: string }) => string | null;
    };
  }
).JobCopilotFill;

// Every file Chrome loads, as text.
const SOURCES = import.meta.glob("../../extension/*.{js,html,json}", {
  query: "?raw",
  import: "default",
  eager: true,
}) as Record<string, string>;
const WHY = "Why do you want to join Example Labs?";
const PLAN: Entry[] = [
  { name: "first_name", label: "First Name", value: "Sam" },
  { name: "last_name", label: "Last Name", value: "Rivera" },
  { name: "email", label: "Email", value: "sam@example.com" },
  { name: null, label: WHY, value: "I ship retrieval systems." },
];

function form(extra = "") {
  document.body.innerHTML = `
    <form id="application">
      <label for="first_name">First Name*</label><input id="first_name" name="first_name" type="text" />
      <label for="last_name">Last Name *</label><input id="last_name" name="last_name" type="text" />
      <label for="email">Email</label><input id="email" name="email" type="text" />
      <label for="q2">${WHY}</label><textarea id="q2" name="question_2"></textarea>
      <label for="resume">Resume/CV</label><input id="resume" type="file" />
      <label for="gender">Gender</label><select id="gender"><option>Decline</option></select>
      ${extra}
      <button type="submit">Submit application</button>
    </form>`;
  return document.getElementById("application") as HTMLFormElement;
}

const value = (id: string) => (document.getElementById(id) as HTMLInputElement).value;

afterEach(() => {
  document.body.innerHTML = "";
});

describe("the extension's fill", () => {
  it("fills name, email and written answers, and only text fields", async () => {
    form();

    const report = await fill(document, PLAN, 0);

    expect(report).toEqual({ filled: ["First Name", "Last Name", "Email", WHY], left: [] });
    expect([value("first_name"), value("last_name"), value("email"), value("q2")]).toEqual([
      "Sam",
      "Rivera",
      "sam@example.com",
      "I ship retrieval systems.",
    ]);
    expect((document.getElementById("resume") as HTMLInputElement).files?.length ?? 0).toBe(0);
  });

  it("fires the events a person's typing would, so the page's form sees the value", async () => {
    form();
    const seen: string[] = [];
    document.getElementById("email")!.addEventListener("input", (event) => {
      seen.push(`${event.type}:${(event.target as HTMLInputElement).value}`);
    });

    await fill(document, PLAN, 0);

    expect(seen).toEqual(["input:sam@example.com"]);
  });

  it("leaves what it's unsure of: typed fields, missing, repeated or guarded ones", async () => {
    form(`
      <label for="code">Security code</label><input id="code" name="security_code" type="text" />
      <div class="g-recaptcha"><label for="cap">Answer</label><input id="cap" type="text" /></div>
      <label for="a1">Portfolio</label><input id="a1" type="text" />
      <label for="a2">Portfolio</label><input id="a2" type="text" />`);
    (document.getElementById("first_name") as HTMLInputElement).value = "Sammy";

    const report = await fill(
      document,
      [
        ...PLAN.slice(0, 1),
        { label: "Security code", value: "123456" },
        { label: "Answer", value: "x" },
        { label: "Portfolio", value: "https://example.com" },
        { label: "Cover letter", value: "text" },
        // A contact name whose label doesn't confirm it isn't trusted.
        { name: "email", label: "Email", value: "sam@example.com" },
      ],
      0,
    );

    expect(value("first_name")).toBe("Sammy");
    expect(value("code") + value("cap") + value("a1") + value("a2")).toBe("");
    expect(report.left).toEqual([
      { label: "First Name", reason: "you'd already filled it" },
      { label: "Security code", reason: "no matching field; fill it yourself" },
      { label: "Answer", reason: "no matching field; fill it yourself" },
      { label: "Portfolio", reason: "more than one matching field; fill it yourself" },
      { label: "Cover letter", reason: "no matching field; fill it yourself" },
    ]);
    expect(report.filled).toEqual(["Email"]);
  });

  it("fills a field the form cleared once more, and reports one it keeps clearing", async () => {
    form();
    let firstNameClears = 1;
    const clearSoon = (id: string, times: () => boolean) =>
      document.getElementById(id)!.addEventListener("input", (event) => {
        const field = event.target as HTMLInputElement;
        if (times()) setTimeout(() => (field.value = ""), 1);
      });
    clearSoon("first_name", () => firstNameClears-- > 0);
    clearSoon("email", () => true);

    const report = await fill(document, PLAN, 20);

    expect(value("first_name")).toBe("Sam");
    expect(report.filled).toEqual(["First Name", "Last Name", WHY]);
    expect(report.left).toEqual([{ label: "Email", reason: "the form cleared it; type it yourself" }]);
  });

  it("never submits the form or clicks anything", async () => {
    const application = form();
    const submitted = vi.fn((event: Event) => event.preventDefault());
    const clicked = vi.fn();
    application.addEventListener("submit", submitted);
    application.addEventListener("click", clicked, true);
    application.addEventListener("keydown", clicked, true);

    await fill(document, PLAN, 0);

    expect(submitted).not.toHaveBeenCalled();
    expect(clicked).not.toHaveBeenCalled();
  });

  it("finds the Greenhouse job on hosted and embedded forms only", () => {
    const id = (href: string) => greenhouseJobId({ href });

    expect(id("https://job-boards.greenhouse.io/examplelabs/jobs/4001")).toBe("4001");
    expect(id("https://boards.greenhouse.io/examplelabs/jobs/4001?gh_src=x")).toBe("4001");
    expect(id("https://job-boards.greenhouse.io/embed/job_app?for=examplelabs&token=4001")).toBe("4001");
    expect(id("https://job-boards.greenhouse.io.example.com/examplelabs/jobs/4001")).toBeNull();
    expect(id("https://careers.example.com/jobs/4001")).toBeNull();
    expect(id("https://job-boards.greenhouse.io/embed/job_app?token=40x1")).toBeNull();
  });
});

describe("a Greenhouse form's frame", () => {
  it("answers with its Job Posting's ID, and fills only a plan made for that Job Posting", async () => {
    type Listener = (message: unknown, sender: unknown, reply: (answer: unknown) => void) => boolean;
    let listener: Listener = () => false;
    vi.stubGlobal("chrome", {
      runtime: { onMessage: { addListener: (heard: Listener) => (listener = heard) } },
    });
    // @ts-expect-error: a plain script with no exports, loaded for its listener.
    await import("../../extension/content.js");
    form();
    const ask = (message: unknown) =>
      new Promise((done) => {
        if (!listener(message, {}, done)) setTimeout(() => done("no answer"), 50);
      });

    expect(await ask({ type: "job" })).toEqual({ jobId: "4001" });
    // A plan for another Job Posting, as when the tab moved on before filling, fills nothing.
    expect(await ask({ type: "fill", jobId: "4999", plan: PLAN })).toBe("no answer");
    expect(value("first_name")).toBe("");

    const report = (await ask({ type: "fill", jobId: "4001", plan: PLAN })) as Report;
    expect(report.filled).toContain("First Name");
    expect(value("first_name")).toBe("Sam");
    vi.unstubAllGlobals();
  });
});

describe("the extension's code", () => {
  const code = Object.entries(SOURCES).map(([path, text]) => [path.split("/").pop()!, text] as const);

  it("has no way to submit, click or press a key", () => {
    // With comments set aside, the scripts never so much as name these, however they'd be
    // reached: form.submit(), submit.call(form), form["requestSubmit"]() or a made-up click.
    const forbidden =
      /\b(submit|requestSubmit|click|MouseEvent|PointerEvent|KeyboardEvent|SubmitEvent|InputEvent|keydown|keypress|keyup)\b|chrome\.(debugger|scripting)|\beval\b|\bFunction\s*\(/i;
    const scripts = code.filter(([name]) => name.endsWith(".js"));
    expect(scripts.map(([name]) => name)).toEqual(
      expect.arrayContaining(["background.js", "content.js", "fill.js", "popup.js"]),
    );
    for (const [name, text] of scripts) {
      let withoutComments = text.replace(/\/\*[\s\S]*?\*\/|\/\/.*$/gm, "");
      // The one allowed mention: the popup listening for the person's own click on its button.
      if (name === "popup.js") withoutComments = withoutComments.replace('addEventListener("click"', "");
      expect([name, withoutComments.match(forbidden)?.[0] ?? null]).toEqual([name, null]);
    }
    // The popup page runs only its own script file: no inline script or handler.
    expect(SOURCES["../../extension/popup.html"]).not.toMatch(/<script(?![^>]*\bsrc=)|\son\w+\s*=/i);
  });

  it("matches only Greenhouse's hosts and the local app, and stores nothing", () => {
    const manifest = JSON.parse(SOURCES["../../extension/manifest.json"]);
    const greenhouse = ["https://job-boards.greenhouse.io/*", "https://boards.greenhouse.io/*"];

    expect(manifest.content_scripts.flatMap((s: { matches: string[] }) => s.matches)).toEqual(greenhouse);
    expect(manifest.host_permissions).toEqual([...greenhouse, "http://127.0.0.1:8765/*"]);
    expect(manifest.permissions ?? []).toEqual([]);
    for (const [name, text] of code) {
      expect([name, /localStorage|sessionStorage|chrome\.storage|indexedDB|document\.cookie/.test(text)]).toEqual([
        name,
        false,
      ]);
    }
  });
});
