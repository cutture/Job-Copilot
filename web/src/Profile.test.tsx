import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { Profile } from "./Profile";
import { type Answer, fakeApi } from "./test/fakeApi";

const baseProfile = {
  resume_filename: "resume.pdf",
  resume_text: "Sam Rivera\nPython Developer, Example Co",
  extraction_status: "done",
  name: null,
  contact: null,
  work_authorization: null,
  lives_in: null,
  education: null,
  search_window_days: 15,
  accent_colour: "navy",
  custom_sections: ["Volunteering", "Open Source"],
  show_photo: false,
  has_photo: false,
  photo_from_resume: false,
  languages: ["English"],
  seniority: null,
  roles: [],
  work_type: "employment_and_freelance",
  min_pay: [],
  location_arrangements: ["remote"],
  location_places: [],
  github_username: null,
  resume_reader: { name: "Anthropic", policy_url: "https://privacy.claude.com/" },
  evidence: [
    { id: 1, text: "Python Developer at Example Co", origin: "resume", confirmed: false, created_at: "" },
    { id: 2, text: "Ran Kubernetes services", origin: "self_reported", confirmed: true, created_at: "" },
  ],
};

// What the Profile screen requests: each answers with the Profile, a delete with an empty 204.
function routes(profile: object = baseProfile): Record<string, Answer> {
  const deleted = new Response(null, { status: 204 });
  return {
    "GET /api/profile": profile,
    "PUT /api/profile": profile,
    "PATCH /api/evidence/1": profile,
    "DELETE /api/evidence/2": deleted,
    "POST /api/evidence": profile,
    "POST /api/evidence/confirm-all": profile,
    "POST /api/profile/resume/read-again": profile,
    "POST /api/profile/photo": profile,
    "DELETE /api/profile/photo": deleted,
    "POST /api/github": profile,
    "DELETE /api/github": deleted,
  };
}

describe("Profile setup", () => {
  it("puts Save Profile in its own header, ready once the Profile has loaded", async () => {
    fakeApi(routes());
    render(<Profile />);

    expect(screen.getByRole("heading", { level: 1, name: "Profile" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save Profile" }) as HTMLButtonElement).disabled).toBe(true);
    await screen.findByText("Python Developer at Example Co");
    expect((screen.getByRole("button", { name: "Save Profile" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("keeps the header above the report once everything is deleted, with nothing left to save", async () => {
    const report = { deleted: { "Evidence items": 2 }, not_deleted: ["Files you downloaded"], notes: [] };
    fakeApi({ ...routes(), "POST /api/delete-everything": report });
    render(<Profile />);

    fireEvent.change(await screen.findByLabelText("Type DELETE to confirm"), { target: { value: "DELETE" } });
    fireEvent.click(screen.getByRole("button", { name: "Delete Everything" }));

    expect(await screen.findByRole("region", { name: "Everything is deleted" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "Profile" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Save Profile" })).toBeNull();
  });

  it("keeps each part of the Profile in its own card", async () => {
    fakeApi(routes({ ...baseProfile, extraction_status: "failed" }));
    render(<Profile />);

    const card = async (name: string) => within(await screen.findByRole("region", { name }));
    (await card("Your Resume")).getByRole("button", { name: "Try reading it again" });
    (await card("Your Resume")).getByLabelText("Upload your resume (PDF or DOCX)");
    (await card("What We Understood")).getByLabelText("GitHub username");
    (await card("What We Understood")).getByRole("button", { name: "Add as self-reported" });
    (await card("Facts About You")).getByLabelText("Your name");
    (await card("Facts About You")).getByRole("button", { name: "Add a resume section" });
    (await card("What You're Looking For")).getByRole("button", { name: "Add a currency" });
    (await card("What You're Looking For")).getByLabelText("Search Window, in days");
    (await card("Delete Everything")).getByLabelText("Type DELETE to confirm");
  });

  it("shows the resume beside what was understood, marking self-reported Evidence", async () => {
    fakeApi(routes());
    render(<Profile />);

    expect(await screen.findByText(/Python Developer, Example Co/)).toBeTruthy();
    const proposed = screen.getByText("Python Developer at Example Co").closest("li")!;
    expect(within(proposed).getByRole("button", { name: "Confirm" })).toBeTruthy();
    const self = screen.getByText("Ran Kubernetes services").closest("li")!;
    expect(within(self).getByText("Self-reported")).toBeTruthy();
  });

  it("confirms an Evidence item", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);
    const item = (await screen.findByText("Python Developer at Example Co")).closest("li")!;

    fireEvent.click(within(item).getByRole("button", { name: "Confirm" }));

    await vi.waitFor(() =>
      expect(calls).toContainEqual({
        method: "PATCH",
        url: "/api/evidence/1",
        body: { confirmed: true },
      }),
    );
  });

  it("corrects an Evidence item", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);
    const item = (await screen.findByText("Python Developer at Example Co")).closest("li")!;

    fireEvent.click(within(item).getByRole("button", { name: "Edit" }));
    fireEvent.change(within(item).getByRole("textbox"), {
      target: { value: "Python Developer at Example Co, 2021 to present" },
    });
    fireEvent.click(within(item).getByRole("button", { name: "Save and confirm" }));

    await vi.waitFor(() =>
      expect(calls).toContainEqual({
        method: "PATCH",
        url: "/api/evidence/1",
        body: { text: "Python Developer at Example Co, 2021 to present" },
      }),
    );
  });

  it("deletes an Evidence item only after one confirmation", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);
    const item = (await screen.findByText("Ran Kubernetes services")).closest("li")!;

    fireEvent.click(within(item).getByRole("button", { name: "Delete" }));
    expect(calls.some((call) => call.method === "DELETE")).toBe(false);
    fireEvent.click(within(item).getByRole("button", { name: "Yes, delete" }));

    await vi.waitFor(() =>
      expect(calls.some((call) => call.method === "DELETE" && call.url === "/api/evidence/2")).toBe(true),
    );
  });

  it("adds self-reported Evidence", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);
    await screen.findByText("Ran Kubernetes services");

    fireEvent.change(screen.getByLabelText("Add something your resume misses"), {
      target: { value: "Mentored two interns" },
    });
    fireEvent.click(screen.getByRole("button", { name: "Add as self-reported" }));

    await vi.waitFor(() =>
      expect(calls).toContainEqual({
        method: "POST",
        url: "/api/evidence",
        body: { text: "Mentored two interns" },
      }),
    );
  });

  it("saves where the person lives separately from their Location Preference", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);
    expect(((await screen.findByLabelText("Languages")) as HTMLInputElement).value).toBe("English");

    fireEvent.change(screen.getByLabelText("Where you live"), { target: { value: "Austin, US" } });
    fireEvent.change(screen.getByLabelText("Education"), { target: { value: "BSc Computer Science" } });
    fireEvent.change(screen.getByLabelText("Search Window, in days"), { target: { value: "10" } });
    fireEvent.change(screen.getByLabelText(/Accent colour/), { target: { value: "teal" } });
    fireEvent.change(screen.getByLabelText("Countries or cities you'd work in"), {
      target: { value: "US, San Francisco" },
    });
    fireEvent.click(screen.getByLabelText("Hybrid"));
    fireEvent.click(screen.getByRole("button", { name: "Add a currency" }));
    fireEvent.change(screen.getByLabelText("Currency"), { target: { value: "usd" } });
    fireEvent.change(screen.getByLabelText("Yearly, for employment"), { target: { value: "120000" } });
    fireEvent.change(screen.getByLabelText("Hourly, for freelance"), { target: { value: "70" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Profile" }));

    await vi.waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
    expect(calls.find((call) => call.method === "PUT")!.body).toEqual(
      expect.objectContaining({
        lives_in: "Austin, US",
        education: "BSc Computer Science",
        search_window_days: 10,
        accent_colour: "teal",
        location_places: ["US", "San Francisco"],
        location_arrangements: ["remote", "hybrid"],
        languages: ["English"],
        min_pay: [{ currency: "USD", yearly: 120000, hourly: 70 }],
      }),
    );
  });

  it("adds, renames and removes custom resume sections", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);

    fireEvent.change(await screen.findByLabelText("Resume section 1"), { target: { value: "Community Work" } });
    fireEvent.click(screen.getByRole("button", { name: "Remove Open Source" }));
    fireEvent.click(screen.getByRole("button", { name: "Add a resume section" }));
    fireEvent.change(screen.getByLabelText("Resume section 2"), { target: { value: "Talks" } });
    fireEvent.click(screen.getByRole("button", { name: "Save Profile" }));

    await vi.waitFor(() => expect(calls.some((call) => call.method === "PUT")).toBe(true));
    expect(calls.find((call) => call.method === "PUT")!.body).toEqual(
      expect.objectContaining({ custom_sections: ["Community Work", "Talks"] }),
    );
  });

  it("shows the resume's own photo without asking", async () => {
    fakeApi(routes({ ...baseProfile, has_photo: true, photo_from_resume: true }));
    render(<Profile />);

    expect(await screen.findByRole("img", { name: "Your photo" })).toBeTruthy();
    expect(screen.queryByLabelText("Add a photo to my resume")).toBeNull();
    expect(screen.queryByLabelText("Upload a photo")).toBeNull();
  });

  it("offers an upload only once Add a photo is ticked, and uploads and removes it", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);

    const tick = await screen.findByLabelText("Add a photo to my resume");
    expect((tick as HTMLInputElement).checked).toBe(false);
    expect(screen.queryByLabelText("Upload a photo")).toBeNull();
    fireEvent.click(tick);
    const file = new File(["x"], "me.png", { type: "image/png" });
    fireEvent.change(screen.getByLabelText("Upload a photo"), { target: { files: [file] } });
    await vi.waitFor(() => expect(calls.some((call) => call.url === "/api/profile/photo")).toBe(true));

    cleanup();
    const withPhoto = fakeApi(routes({ ...baseProfile, show_photo: true, has_photo: true })).calls;
    render(<Profile />);
    expect(await screen.findByRole("img", { name: "Your photo" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove photo" }));
    await vi.waitFor(() =>
      expect(withPhoto.map((call) => `${call.method} ${call.url}`)).toContain("DELETE /api/profile/photo"),
    );
  });

  it("asks for the currency of a minimum saved without one", async () => {
    fakeApi(routes({ ...baseProfile, min_pay: [{ currency: null, yearly: 120000, hourly: null }] }));
    render(<Profile />);

    expect(await screen.findByText("Choose the currency for this amount. Until then Filter doesn't use it.")).toBeTruthy();
    expect((screen.getByLabelText("Yearly, for employment") as HTMLInputElement).value).toBe("120000");
  });

  it("explains why an upload was refused", async () => {
    fakeApi({
      ...routes(),
      "POST /api/profile/resume": new Response(
        JSON.stringify({ detail: "We found no text in this file. Scanned resumes aren't supported yet." }),
        { status: 422 },
      ),
    });
    render(<Profile />);
    await screen.findByText("Ran Kubernetes services");

    fireEvent.change(screen.getByLabelText("Upload your resume (PDF or DOCX)"), {
      target: { files: [new File(["x"], "scan.pdf")] },
    });

    expect((await screen.findByRole("alert")).textContent).toContain("Scanned resumes");
  });

  it("says which provider the resume text goes to, and links its data policy", async () => {
    const groq = { name: "Groq", policy_url: "https://console.groq.com/docs/your-data" };
    fakeApi(routes({ ...baseProfile, resume_reader: groq }));
    render(<Profile />);

    expect(await screen.findByText(/Its text is sent to Groq, the provider/)).toBeTruthy();
    expect(screen.queryByText(/Anthropic/)).toBeNull();
    const link = screen.getByRole("link", { name: "Groq's data policy" });
    expect(link.getAttribute("href")).toBe(groq.policy_url);
  });

  it("says nothing is sent when no AI model can read the resume now", async () => {
    fakeApi(routes({ ...baseProfile, resume_reader: null }));
    render(<Profile />);

    expect(await screen.findByText(/No AI model can read it right now, so nothing is sent/)).toBeTruthy();
    expect(screen.queryByText(/data policy/)).toBeNull();
  });

  it("reports a failed delete instead of failing silently", async () => {
    fakeApi({ ...routes(), "DELETE /api/evidence/2": new Response(null, { status: 500 }) });
    render(<Profile />);
    const item = (await screen.findByText("Ran Kubernetes services")).closest("li")!;

    fireEvent.click(within(item).getByRole("button", { name: "Delete" }));
    fireEvent.click(within(item).getByRole("button", { name: "Yes, delete" }));

    expect((await screen.findByRole("alert")).textContent).toContain("couldn't");
  });

  it("offers to read the resume again after a failure", async () => {
    const { calls } = fakeApi(routes({ ...baseProfile, extraction_status: "failed", evidence: [] }));
    render(<Profile />);

    fireEvent.click(await screen.findByRole("button", { name: "Try reading it again" }));

    await vi.waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.url === "/api/profile/resume/read-again")).toBe(true),
    );
  });

  it("links to Anthropic's data policy", async () => {
    fakeApi(routes());
    render(<Profile />);

    const link = await screen.findByRole("link", { name: "Anthropic's data policy" });
    expect(link.getAttribute("href")).toBe("https://privacy.claude.com/");
  });

  it("confirms all unconfirmed items after one more click", async () => {
    const { calls } = fakeApi(routes());
    render(<Profile />);

    fireEvent.click(await screen.findByRole("button", { name: "Confirm all (1)" }));
    expect(calls.some((c) => c.url === "/api/evidence/confirm-all")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "I've read them. Confirm all 1" }));

    await vi.waitFor(() =>
      expect(calls.some((c) => c.method === "POST" && c.url === "/api/evidence/confirm-all")).toBe(true),
    );
  });

  it("says when Evidence couldn't be read from the resume", async () => {
    fakeApi(routes({ ...baseProfile, extraction_status: "failed", evidence: [] }));
    render(<Profile />);

    expect(await screen.findByText(/couldn't read Evidence from your resume/)).toBeTruthy();
  });
});

describe("GitHub", () => {
  it("connects a username and shows its repositories as GitHub items to confirm", async () => {
    const connected = {
      ...baseProfile,
      github_username: "invented-person",
      evidence: [
        ...baseProfile.evidence,
        { id: 3, text: "GitHub project rag-search: Hybrid retrieval.", origin: "github", confirmed: false, created_at: "" },
      ],
    };
    const { calls } = fakeApi({ ...routes(), "POST /api/github": connected });
    render(<Profile />);

    expect(await screen.findByText(/Only public repositories are read/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("GitHub username"), { target: { value: "invented-person" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByText(/Connected as/)).toBeTruthy();
    const item = screen.getByText("GitHub project rag-search: Hybrid retrieval.").closest("li")!;
    // Marked with a GitHub pill beside its Not confirmed one.
    expect(within(item).getByText("GitHub").className).toBe("pill");
    expect(within(item).getByText("Not confirmed").className).toBe("pill pill-amber");
    expect(calls.find((c) => c.url === "/api/github")?.body).toEqual({ username: "invented-person" });
    expect(screen.getByRole("button", { name: "Refresh from GitHub" })).toBeTruthy();
    expect(screen.getByText(/Connected as/).textContent).toContain("invented-person, 1 repository read.");
  });

  it("asks before disconnecting, and nudges for a missing description", async () => {
    const connected = {
      ...baseProfile,
      github_username: "invented-person",
      evidence: [
        { id: 3, text: "GitHub project bare (no description).", origin: "github", confirmed: false, created_at: "" },
      ],
    };
    const { calls } = fakeApi({
      ...routes(connected),
      "DELETE /api/github": { ...connected, github_username: null, evidence: [] },
    });
    render(<Profile />);

    expect(await screen.findByText(/This repository has no description/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Disconnect" }));
    expect(screen.getByText(/Its 1 unconfirmed item is deleted; confirmed ones stay/)).toBeTruthy();
    expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/github")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Yes, delete" }));

    expect(await screen.findByLabelText("GitHub username")).toBeTruthy();
  });

  it("says why GitHub couldn't be read", async () => {
    fakeApi({
      ...routes(),
      "POST /api/github": new Response(JSON.stringify({ detail: "GitHub has no user named nobody-here. Check the username's spelling, then Connect again." }), {
        status: 422,
      }),
    });
    render(<Profile />);

    fireEvent.change(await screen.findByLabelText("GitHub username"), { target: { value: "nobody-here" } });
    fireEvent.click(screen.getByRole("button", { name: "Connect" }));

    expect((await screen.findByRole("alert")).textContent).toContain("Check the username's spelling, then Connect again.");
  });
});
