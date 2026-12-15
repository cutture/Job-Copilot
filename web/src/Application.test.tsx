import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Application } from "./Application";
import type { ApplicationData } from "./Application";
import { fakeApi } from "./test/fakeApi";

const python = { text: "Python Developer, Example Co, Jan 2021 to present", origin: "resume" as const, id: 1 };
const mentoring = { text: "I mentor two junior engineers each week", origin: "self_reported" as const, id: 2 };

function application(
  status: "generating" | "waiting" | "ready",
  changes: Partial<ApplicationData> = {},
): ApplicationData {
  const ready = status === "ready";
  return {
    id: "a",
    title: "Applied AI Engineer",
    employer: "Northwind Labs",
    source: "Greenhouse",
    apply_url: "https://job-boards.greenhouse.io/northwindlabs/jobs/1",
    reviewed: false,
    submitted_at: null,
    outcome: null,
    cost_usd: "0.0061",
    name: "Sam Rivera",
    contact: "sam@example.com",
    accent_colour: "teal",
    has_photo: false,
    ...changes,
    pack: {
      version: 1,
      status,
      warning: status === "waiting" ? "Our AI model isn't responding, so this Application Pack is waiting." : null,
      model: ready ? "anthropic/claude-haiku-5-5" : null,
      resume: ready
        ? {
            sections: [
              { kind: "skills", heading: "Skills", claims: [{ text: "Python", evidence: [python] }], groups: [], roles: [] },
              {
                kind: "experience",
                heading: "Experience",
                claims: [],
                groups: [],
                roles: [{ heading: { text: python.text, evidence: [python] }, lines: [] }],
              },
            ],
          }
        : null,
      cover_letter: ready
        ? {
            paragraphs: [
              [{ text: "Dear Northwind Labs hiring team,", evidence: [] }],
              [{ text: "I mentor junior engineers every week.", evidence: [mentoring] }],
            ],
          }
        : null,
      removed_claims: ready
        ? [
            {
              text: "Led a team of six engineers",
              kind: "stretched",
              reason: "It goes beyond what your Evidence says: “Member of a team”",
              next_step: "If it's true, add Evidence for it to your Profile, then Check again.",
              id: "e0b1",
              kept: false,
              cant_keep: null,
              can_check: true,
            },
          ]
        : null,
      extra_care: false,
      change_requests: [],
      has_previous: false,
      estimate_usd: ready ? "0.0061" : null,
      change_request_limit: 500,
      requirements: ready
        ? [
            { requirement: "Python", kind: "must_have", result: "met", evidence_ids: [1] },
            { requirement: "Mentoring", kind: "nice_to_have", result: "met", evidence_ids: [2] },
            { requirement: "Terraform", kind: "nice_to_have", result: "missing", evidence_ids: [] },
            {
              requirement: "Right to work in the UK",
              kind: "hard_blocker",
              result: "met",
              evidence_ids: [],
              profile_field: "work_authorization",
            },
          ]
        : null,
      coverage: ready
        ? {
            score: 75,
            counted: [
              { requirement: "Python", kind: "must_have", result: "met", in_resume: true },
              { requirement: "Retrieval", kind: "must_have", result: "partial", in_resume: true },
              { requirement: "SQL", kind: "must_have", result: "met", in_resume: false },
              { requirement: "Terraform", kind: "nice_to_have", result: "missing", in_resume: null },
            ],
          }
        : null,
    },
  };
}

describe("Application", () => {
  it("shows both verified documents, the Evidence and the Removed Claims", async () => {
    fakeApi({ "GET /api/applications/a": () => application("ready") });

    render(<Application id="a" go={() => {}} />);

    const resume = await screen.findByLabelText("Resume");
    expect([...resume.querySelectorAll("h4")].map((h) => h.textContent)).toEqual(["Skills", "Experience"]);
    expect(screen.getByLabelText("Cover letter").textContent).toContain("Dear Northwind Labs hiring team,");
    // As the files download: name and contact line on top, the letter signed with the name.
    expect(resume.textContent!.startsWith("Sam Riverasam@example.com")).toBe(true);
    expect(screen.getByLabelText("Cover letter").textContent!.endsWith("Sam Rivera")).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Review 1 Claim" }));
    expect(screen.getByText("Led a team of six engineers").tagName).toBe("S");
    expect(screen.getByText(/goes beyond what your Evidence says/)).toBeTruthy();
  });

  it("opens a Claim's Evidence from either document: source, quote and Requirement answered", async () => {
    fakeApi({ "GET /api/applications/a": () => application("ready") });
    render(<Application id="a" go={() => {}} />);
    const panel = await screen.findByRole("tabpanel", { name: "Evidence" });

    // The first Claim with Evidence is open to start with.
    expect(panel.textContent).toContain("Direct Evidence");
    expect(panel.textContent).toContain("From: Your resume");
    expect(panel.textContent).toContain("Quote: “Python Developer, Example Co, Jan 2021 to present”");
    expect(panel.textContent).toContain("Answers: Python (Met)");

    const letter = screen.getByLabelText("Cover letter");
    // Opened from the keyboard too.
    fireEvent.keyDown(within(letter).getByRole("button", { name: "I mentor junior engineers every week." }), {
      key: "Enter",
    });

    expect(panel.textContent).toContain("Self-reported");
    expect(panel.textContent).toContain("From: A Profile entry you wrote");
    expect(panel.textContent).toContain("Answers: Mentoring (Met)");
    // A Claim with no Evidence, such as the greeting, isn't underlined or clickable.
    expect(within(letter).queryByRole("button", { name: "Dear Northwind Labs hiring team," })).toBeNull();
  });

  it("shows each Requirement's result and where the Pack uses it on the coverage tab", async () => {
    fakeApi({ "GET /api/applications/a": () => application("ready") });
    const go = vi.fn();
    render(<Application id="a" go={go} />);

    fireEvent.click(await screen.findByRole("tab", { name: "Requirement coverage" }));
    const coverage = screen.getByRole("tabpanel", { name: "Requirement coverage" });

    expect(coverage.textContent).toContain("Keyword coverage: 75%");
    // The same "in your resume" the keyword score counts.
    expect(coverage.textContent).toContain("Python Must-have, Met, in your resume");
    expect(coverage.textContent).toContain("Right to work in the UK Hard Blocker, MetDecided by your Profile.");
    expect(coverage.textContent).toContain("Terraform Nice-to-have, Missing");
    fireEvent.click(within(coverage).getByRole("button", { name: "Add to Profile" }));
    expect(go).toHaveBeenCalledWith({ view: "profile", evidenceDraft: "Terraform" });

    // A Claim that uses a Requirement opens its Evidence.
    fireEvent.click(within(coverage).getByRole("button", { name: "I mentor junior engineers every week." }));
    expect(screen.getByRole("tabpanel", { name: "Evidence" }).textContent).toContain("Self-reported");
  });

  it("says when a Pack was written before Claims were linked to Requirements", async () => {
    const older = application("ready");
    for (const claim of [
      ...older.pack!.resume!.sections.flatMap((section) => [...section.claims, ...section.roles.map((role) => role.heading)]),
      ...older.pack!.cover_letter!.paragraphs.flat(),
    ])
      claim.evidence = claim.evidence.map((item) => ({ ...item, id: null }));
    fakeApi({ "GET /api/applications/a": () => older });
    render(<Application id="a" go={() => {}} />);

    expect((await screen.findByRole("tabpanel", { name: "Evidence" })).textContent).toContain(
      "Answers: not linked to a Requirement",
    );
    fireEvent.click(screen.getByRole("tab", { name: "Requirement coverage" }));
    expect(screen.getByRole("note").textContent).toContain("written before Claims were linked to Requirements");
    expect(screen.queryByText(/Not used in this Pack/)).toBeNull();
  });

  it("keeps a Removed Claim only after a warning and a second confirmation, one Claim at a time", async () => {
    const kept = application("ready");
    kept.pack!.removed_claims![0].kept = true;
    kept.pack!.resume!.sections[0].claims.push({ text: "Led a team of six engineers", evidence: [], kept: true });
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready"),
      "POST /api/applications/a/removed/e0b1/keep": () => kept,
    });
    render(<Application id="a" go={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Review 1 Claim" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep anyway" }));
    const warning = screen.getByRole("alertdialog", { name: "Keep this Claim?" });
    expect(warning.textContent).toContain("We found no Evidence for it in your resume or Profile");
    expect(screen.queryByRole("button", { name: /keep all/i })).toBeNull();
    fireEvent.click(within(warning).getByRole("button", { name: "Cancel" }));
    expect(api.calls).not.toContainEqual(expect.objectContaining({ method: "POST", url: "/api/applications/a/removed/e0b1/keep" }));

    fireEvent.click(screen.getByRole("button", { name: "Keep anyway" }));
    fireEvent.click(screen.getByRole("button", { name: "Keep it, it's true" }));

    // Labelled in the resume and the list, with Stop keeping to undo it.
    expect(await screen.findByRole("button", { name: "Stop keeping" })).toBeTruthy();
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", url: "/api/applications/a/removed/e0b1/keep" }));
    // The API keeps nothing unless the request says the warning was confirmed.
    expect(api.calls.find((c) => c.method === "POST")!.body).toEqual({ confirmed: true });
    expect(within(screen.getByLabelText("Resume")).getByText("Kept by you")).toBeTruthy();
  });

  it("stops keeping a Claim, checks a Claim again and adds Evidence for one", async () => {
    const kept = application("ready");
    kept.pack!.removed_claims![0].kept = true;
    const api = fakeApi({
      "GET /api/applications/a": () => kept,
      "DELETE /api/applications/a/removed/e0b1/keep": () => application("ready"),
      "POST /api/applications/a/removed/e0b1/check": () => application("ready"),
    });
    const go = vi.fn();
    render(<Application id="a" go={go} />);

    fireEvent.click(await screen.findByRole("button", { name: "Review 1 Claim" }));
    fireEvent.click(screen.getByRole("button", { name: "Stop keeping" }));
    fireEvent.click(await screen.findByRole("button", { name: "Check again" }));
    fireEvent.click(screen.getByRole("button", { name: "Add Evidence" }));

    await screen.findByRole("button", { name: "Check again" });
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "DELETE", url: "/api/applications/a/removed/e0b1/keep" }));
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", url: "/api/applications/a/removed/e0b1/check" }));
    expect(go).toHaveBeenCalledWith({ view: "profile", evidenceDraft: "Led a team of six engineers" });
  });

  it("says why a Removed Claim can't be kept, and nothing changes once Submitted", async () => {
    const tooLong = application("ready");
    tooLong.pack!.removed_claims![0] = {
      ...tooLong.pack!.removed_claims![0],
      cant_keep: "It's too long to keep.",
      can_check: false,
    };
    fakeApi({ "GET /api/applications/a": () => tooLong });
    render(<Application id="a" go={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Review 1 Claim" }));
    expect(screen.getByText("It's too long to keep.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Keep anyway" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Check again" })).toBeNull();

    cleanup();
    fakeApi({ "GET /api/applications/a": () => application("ready", { reviewed: true, submitted_at: "2026-11-04T10:00:00Z" }) });
    render(<Application id="a" go={() => {}} />);
    fireEvent.click(await screen.findByRole("button", { name: "Review 1 Claim" }));
    expect(screen.getByText("Led a team of six engineers")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Keep anyway" })).toBeNull();
  });

  it("asks for changes below the documents and goes back to the previous version", async () => {
    const second = application("ready");
    second.pack = { ...second.pack!, version: 2, change_requests: ["Shorten the cover letter."], has_previous: true };
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready"),
      "POST /api/applications/a/changes": () => ({ ...second, pack: { ...second.pack!, status: "generating" } }),
      "POST /api/applications/a/previous": () => application("ready"),
    });
    const sent: unknown[] = [];
    render(<Application id="a" go={() => {}} />);

    const box = await screen.findByLabelText("What should change?");
    // Below both documents, so it never covers them.
    expect(screen.getByLabelText("Cover letter").compareDocumentPosition(box) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(screen.getByText(/Version 1\. Tone, order, emphasis and length change directly/)).toBeTruthy();
    fireEvent.change(box, { target: { value: "Shorten the cover letter." } });
    fireEvent.click(screen.getByRole("button", { name: "Regenerate (about $0.0061)" }));

    expect(await screen.findByText(/Writing and checking your Application Pack/)).toBeTruthy();
    sent.push(api.calls.find((c) => c.url === "/api/applications/a/changes")!.body);
    expect(sent).toEqual([{ request: "Shorten the cover letter." }]);
    fireEvent.click(screen.getByRole("button", { name: "Back to previous version" }));
    await screen.findByLabelText("What should change?");
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", url: "/api/applications/a/previous" }));
  });

  it("lists what each version was asked, keeps a request that failed to start, and hides once Submitted", async () => {
    const second = application("ready");
    second.pack = { ...second.pack!, version: 2, change_requests: ["Shorten the cover letter."], has_previous: true };
    fakeApi({
      "GET /api/applications/a": () => second,
      "POST /api/applications/a/changes": () => new Response("{}", { status: 500 }),
    });
    render(<Application id="a" go={() => {}} />);

    expect(await screen.findByText("Asked: Shorten the cover letter.")).toBeTruthy();
    const box = screen.getByLabelText<HTMLTextAreaElement>("What should change?");
    fireEvent.change(box, { target: { value: "Warmer, please." } });
    fireEvent.click(screen.getByRole("button", { name: /Regenerate/ }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(box.value).toBe("Warmer, please.");

    cleanup();
    fakeApi({
      "GET /api/applications/a": () => application("ready", { reviewed: true, submitted_at: "2026-11-04T10:00:00Z" }),
    });
    render(<Application id="a" go={() => {}} />);
    await screen.findByLabelText("Resume");
    expect(screen.queryByLabelText("What should change?")).toBeNull();
  });

  it("asks for extra care on a Pack made while evals are failing, without blocking it", async () => {
    const ready = application("ready");
    fakeApi({ "GET /api/applications/a": () => ({ ...ready, pack: { ...ready.pack!, extra_care: true } }) });
    render(<Application id="a" go={() => {}} />);

    expect((await screen.findByRole("note")).textContent).toContain("Extra care: evals are failing");
    expect(screen.getByLabelText("Resume")).toBeTruthy();
  });

  it("shows no documents until the Pack is verified", async () => {
    fakeApi({ "GET /api/applications/a": () => application("generating") });

    render(<Application id="a" go={() => {}} />);

    expect(await screen.findByText("Writing and checking your Application Pack…")).toBeTruthy();
    expect(screen.queryByLabelText("Resume")).toBeNull();
  });

  it("warns when the Pack is waiting and retries it", async () => {
    const api = fakeApi({
      "GET /api/applications/a": () => application("waiting"),
      "POST /api/applications/a/retry": () => application("generating"),
    });
    render(<Application id="a" go={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Retry" }));

    expect(await screen.findByText("Writing and checking your Application Pack…")).toBeTruthy();
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", url: "/api/applications/a/retry" }));
  });

  it("offers every way forward when the Pack can't be written", async () => {
    const api = fakeApi({
      "GET /api/applications/a": () => application("waiting", { apply_url: "https://jobs.example.com/apply" }),
      "POST /api/applications/a/submitted": () => ({
        ...application("waiting", { submitted_at: "2026-11-16T10:00:00Z" }),
        pack: null,
      }),
      "GET /api/check-in-email": () => ({ offer_answered: false, enabled: false }),
      "POST /api/check-in-email/offer-answered": {},
    });
    const go = vi.fn();
    render(<Application id="a" go={go} />);

    const card = (await screen.findByRole("button", { name: "Retry" })).closest("div")!;
    fireEvent.click(within(card).getByRole("button", { name: "Check model settings" }));
    expect(go).toHaveBeenCalledWith({ view: "spending" });
    expect(
      within(card).getByRole("link", { name: "Open employer's application page" }).getAttribute("href"),
    ).toBe("https://jobs.example.com/apply");

    fireEvent.click(within(card).getByRole("button", { name: "I submitted it on their site" }));
    expect(await screen.findByText(/Submitted with your own resume/)).toBeTruthy();
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "POST", url: "/api/applications/a/submitted" }));
    // Marking it Submitted offers the Check-in email, which is off until set up.
    expect(await screen.findByRole("region", { name: "Check-in email offer" })).toBeTruthy();
    // Setting it up opens Settings at the Check-in email card.
    fireEvent.click(screen.getByRole("button", { name: "Set up email" }));
    await vi.waitFor(() => expect(go).toHaveBeenCalledWith({ view: "spending", section: "check-in-email" }));
  });

  it("keeps downloads and Submitted locked until the review is ticked", async () => {
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready"),
      "PUT /api/applications/a/review": () => application("ready", { reviewed: true }),
    });
    render(<Application id="a" go={() => {}} />);

    expect((await screen.findByRole("button", { name: "Resume DOCX" })).hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "I submitted it on their site" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByText(/cost \$0\.0061 so far/)).toBeTruthy();

    fireEvent.click(screen.getByLabelText(/I've reviewed this Application Pack/));

    await vi.waitFor(() =>
      expect(screen.getByRole("button", { name: "Resume DOCX" }).hasAttribute("disabled")).toBe(false),
    );
    expect(screen.getByRole("button", { name: "Cover letter DOCX" }).hasAttribute("disabled")).toBe(false);
    expect(screen.getByRole("link", { name: "Open employer's application page" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "I submitted it on their site" }).hasAttribute("disabled")).toBe(false);
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "PUT", url: "/api/applications/a/review" }));
  });

  it("splits each document's download into PDF and DOCX, and says why they're locked", async () => {
    fakeApi({
      "GET /api/applications/a": () => application("ready"),
      "PUT /api/applications/a/review": () => application("ready", { reviewed: true }),
    });
    render(<Application id="a" go={() => {}} />);

    const resume = await screen.findByRole("group", { name: "Resume downloads" });
    expect(within(resume).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Resume PDF",
      "Resume DOCX",
    ]);
    const letter = screen.getByRole("group", { name: "Cover letter downloads" });
    expect(within(letter).getAllByRole("button").map((b) => b.textContent)).toEqual(["PDF", "DOCX"]);
    // Each locked button points screen readers to the line saying why.
    for (const name of ["Resume PDF", "Cover letter DOCX", "Copy cover letter", "Open employer's application page"]) {
      const why = screen.getByRole("button", { name }).getAttribute("aria-describedby")!;
      expect(document.getElementById(why)!.textContent).toMatch(/unlock once you tick/);
    }

    fireEvent.click(screen.getByRole("button", { name: "Plain pair" }));
    expect(within(resume).getAllByRole("button").map((b) => b.getAttribute("aria-label"))).toEqual([
      "Resume PDF (plain)",
      "Resume DOCX (plain)",
    ]);
    expect(within(resume).getByRole("button", { name: "Resume PDF (plain)" }).hasAttribute("disabled")).toBe(true);

    fireEvent.click(screen.getByLabelText(/I've reviewed this Application Pack/));

    await vi.waitFor(() => expect(screen.queryByText(/unlock once you tick/)).toBeNull());
    expect(within(resume).getByRole("button", { name: "Resume PDF (plain)" }).hasAttribute("disabled")).toBe(false);
  });

  it("keeps the Removed Claims closed behind their banner until asked", async () => {
    const two = application("ready");
    two.pack!.removed_claims!.push({ ...two.pack!.removed_claims![0], id: "f2c3", text: "Ran a 40-person org", kept: true });
    fakeApi({ "GET /api/applications/a": () => two });
    render(<Application id="a" go={() => {}} />);

    const review = await screen.findByRole("button", { name: "Review 2 Claims" });
    expect(screen.getByText("2 Claims without Evidence")).toBeTruthy();
    expect(screen.getByText(/1 kept by you/)).toBeTruthy();
    expect(review.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("button", { name: "Keep anyway" })).toBeNull();

    fireEvent.click(review);

    expect(review.getAttribute("aria-expanded")).toBe("true");
    expect(screen.getByRole("button", { name: "Keep anyway" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Stop keeping" })).toBeTruthy();
  });

  it("reports an Outcome with one click once Submitted", async () => {
    const submitted = { reviewed: true, submitted_at: "2026-11-04T10:00:00Z" };
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready", submitted),
      "PUT /api/applications/a/outcome": () => application("ready", { ...submitted, outcome: "interview" }),
    });
    render(<Application id="a" go={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Interview" }));

    expect((await screen.findByRole("button", { name: "Interview", pressed: true })).textContent).toBe("Interview");
    expect(screen.getByRole("button", { name: /✓ Submitted/ }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByLabelText(/I've reviewed this Application Pack/).hasAttribute("disabled")).toBe(true);
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "PUT", url: "/api/applications/a/outcome" }));
  });

  it("offers a new Pack once the Pack is deleted, and deletes the Application", async () => {
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready"),
      "DELETE /api/applications/a/pack": () => ({ ...application("ready"), pack: null }),
      "POST /api/applications/a/pack": () => application("generating"),
      "DELETE /api/applications/a": () => ({}),
    });
    const go = vi.fn();
    render(<Application id="a" go={go} />);

    fireEvent.click(await screen.findByRole("button", { name: "Delete this Pack" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    fireEvent.click(await screen.findByRole("button", { name: "Write a new Application Pack" }));
    expect(await screen.findByText("Writing and checking your Application Pack…")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Delete this Application" }));
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));
    await vi.waitFor(() => expect(go).toHaveBeenCalledWith({ view: "postings" }));
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "DELETE", url: "/api/applications/a/pack" }));
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "DELETE", url: "/api/applications/a" }));
  });

  it("marks Evidence deleted after a Pack was Submitted", async () => {
    const sent = application("ready", { reviewed: true, submitted_at: "2026-11-04T10:00:00Z" });
    sent.pack!.resume!.sections[0].claims[0].evidence = [{ ...python, deleted: true }];
    fakeApi({ "GET /api/applications/a": () => sent });

    render(<Application id="a" go={() => {}} />);

    expect(await screen.findByText("(Evidence deleted)")).toBeTruthy();
    // A Submitted Application keeps the Pack that was sent.
    expect(screen.queryByRole("button", { name: "Delete this Pack" })).toBeNull();
  });

  it("offers Back to Job Postings at the top and the bottom of the page", async () => {
    fakeApi({ "GET /api/applications/a": () => application("ready") });
    const go = vi.fn();
    render(<Application id="a" go={go} />);

    await screen.findByLabelText("Resume");
    const buttons = screen.getAllByRole("button", { name: "Back to Job Postings" });
    expect(buttons).toHaveLength(2);
    fireEvent.click(buttons[1]);
    expect(go).toHaveBeenCalledWith({ view: "postings" });
  });

  it("shows the photo round beside the name on the styled resume only", async () => {
    fakeApi({ "GET /api/applications/a": () => application("ready", { has_photo: true }) });
    render(<Application id="a" go={() => {}} />);

    const photo = within(await screen.findByLabelText("Resume")).getByRole("img", { name: "Your photo" });
    expect(photo.getAttribute("src")).toBe("/api/profile/photo");
    // Round by the stylesheet's round-photo class, which the screenshots check.
    expect(photo.classList.contains("round-photo")).toBe(true);
    expect(within(screen.getByLabelText("Cover letter")).queryByRole("img")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: "Plain pair" }));

    expect(within(screen.getByLabelText("Resume")).queryByRole("img")).toBeNull();
  });

  it("previews the styled pair by default and switches to the plain pair, downloading the one shown", async () => {
    const saved = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const file = () =>
      new Response("docx", {
        headers: { "content-disposition": "attachment; filename*=UTF-8''Sam-Rivera-Resume-plain.docx" },
      });
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready", { reviewed: true }),
      "GET /api/applications/a/resume.docx?pair=plain": file,
    });
    render(<Application id="a" go={() => {}} />);

    // Styled: the surname in the accent colour, and the role's dates set apart at the right.
    const resume = await screen.findByLabelText("Resume");
    expect(screen.getAllByText("Rivera")[0].style.color).toBe("rgb(15, 94, 94)");
    expect(screen.getByText("Jan 2021 to present")).toBeTruthy();
    expect(screen.getByText("Python Developer, Example Co")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Plain pair" }));

    expect(screen.queryByText("Jan 2021 to present")).toBeNull();
    expect(resume.textContent).toContain(python.text);
    fireEvent.click(screen.getByRole("button", { name: "Resume DOCX (plain)" }));
    await vi.waitFor(() => expect(saved).toHaveBeenCalled());
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "GET", url: "/api/applications/a/resume.docx?pair=plain" }));
    saved.mockRestore();
  });

  it("downloads the PDF of the pair shown, and copies the cover letter once reviewed", async () => {
    const saved = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    const copied: string[] = [];
    Object.defineProperty(navigator, "clipboard", {
      configurable: true,
      value: { writeText: async (text: string) => void copied.push(text) },
    });
    let reviews = 0;
    const pdf = () =>
      new Response("%PDF-", {
        headers: { "content-disposition": "attachment; filename*=UTF-8''Sam-Rivera-Cover-letter.pdf" },
      });
    const api = fakeApi({
      "GET /api/applications/a": () => application("ready"),
      // Ticked, then unticked again.
      "PUT /api/applications/a/review": () => application("ready", { reviewed: (reviews += 1) === 1 }),
      "GET /api/applications/a/cover-letter.pdf?pair=styled": pdf,
    });
    render(<Application id="a" go={() => {}} />);

    // Locked until the review, like every way of taking the documents out.
    expect((await screen.findByRole<HTMLButtonElement>("button", { name: "Copy cover letter" })).disabled).toBe(true);
    expect(screen.getByRole<HTMLButtonElement>("button", { name: "Resume PDF" }).disabled).toBe(true);
    fireEvent.click(screen.getByLabelText("I've reviewed this Application Pack"));

    await vi.waitFor(() =>
      expect(screen.getByRole<HTMLButtonElement>("button", { name: "Copy cover letter" }).disabled).toBe(false),
    );
    fireEvent.click(screen.getByRole("button", { name: "Cover letter PDF" }));
    await vi.waitFor(() => expect(saved).toHaveBeenCalled());
    expect(api.calls).toContainEqual(expect.objectContaining({ method: "GET", url: "/api/applications/a/cover-letter.pdf?pair=styled" }));

    fireEvent.click(screen.getByRole("button", { name: "Copy cover letter" }));
    expect(await screen.findByText("Cover letter copied.")).toBeTruthy();
    expect(copied).toEqual([
      "Dear Northwind Labs hiring team,\n\nI mentor junior engineers every week.\n\nSam Rivera",
    ]);

    // Unticking the review locks copying again, and "copied" no longer shows.
    fireEvent.click(screen.getByLabelText("I've reviewed this Application Pack"));
    await vi.waitFor(() =>
      expect(screen.getByRole<HTMLButtonElement>("button", { name: "Copy cover letter" }).disabled).toBe(true),
    );
    expect(screen.queryByText("Cover letter copied.")).toBeNull();
    saved.mockRestore();
  });

  it("explains a file the ATS check refused instead of downloading it", async () => {
    fakeApi({
      "GET /api/applications/a": () => application("ready", { reviewed: true }),
      "GET /api/applications/a/resume.docx?pair=styled": () =>
        new Response(JSON.stringify({ detail: "This file didn't pass the ATS check, so it can't be downloaded: x" }), {
          status: 409,
        }),
    });
    render(<Application id="a" go={() => {}} />);

    fireEvent.click(await screen.findByRole("button", { name: "Resume DOCX" }));

    expect((await screen.findByRole("alert")).textContent).toContain("didn't pass the ATS check");
  });

  it("asks for a name when the Profile has none", async () => {
    fakeApi({ "GET /api/applications/a": () => application("ready", { name: null, contact: null }) });

    render(<Application id="a" go={() => {}} />);

    expect(await screen.findByText(/Add your name to your Profile/)).toBeTruthy();
  });
});
