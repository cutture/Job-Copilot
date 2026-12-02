import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CheckInEmailOffer, CheckInEmailSettings, Unsubscribe } from "./CheckInEmail";

const off = {
  key_configured: true,
  enabled: false,
  address: null,
  host: null,
  port: null,
  username: null,
  password_saved: false,
  password_readable: false,
  offer_answered: false,
  last_sent_at: null,
};
const saved = { ...off, enabled: true, address: "person@example.com", host: "smtp.example.com", port: 587, username: "person@example.com", password_saved: true, password_readable: true, offer_answered: true };

function serve(routes: Record<string, () => Response>) {
  const calls: string[] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (url: string, init?: RequestInit) => {
      const key = `${init?.method ?? "GET"} ${url}`;
      calls.push(`${key} ${init?.body ?? ""}`.trim());
      return routes[key]?.() ?? new Response("{}", { status: 404 });
    }),
  );
  return calls;
}

const json = (body: unknown, status = 200) => () => new Response(JSON.stringify(body), { status });

afterEach(() => {
  cleanup();
  vi.unstubAllGlobals();
});

describe("CheckInEmailSettings", () => {
  it("is off by default and saves the account to turn it on", async () => {
    const calls = serve({ "GET /api/check-in-email": json(off), "PUT /api/check-in-email": json(saved) });
    render(<CheckInEmailSettings />);

    expect(await screen.findByText("Off")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your email address"), { target: { value: "person@example.com" } });
    fireEvent.change(screen.getByLabelText("SMTP host"), { target: { value: "smtp.example.com" } });
    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "person@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "invented" } });
    fireEvent.click(screen.getByLabelText("Send Check-in emails"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("On")).toBeTruthy();
    expect(calls).toContain(
      'PUT /api/check-in-email {"enabled":true,"address":"person@example.com","host":"smtp.example.com","port":587,"username":"person@example.com","password":"invented"}',
    );
    // The saved password is never shown back.
    expect((screen.getByLabelText(/^Password/) as HTMLInputElement).value).toBe("");
  });

  it("asks for the password again when the key changed", async () => {
    serve({ "GET /api/check-in-email": json({ ...saved, password_readable: false }) });
    render(<CheckInEmailSettings />);

    expect((await screen.findByRole("alert")).textContent).toContain("Type it again and save");
  });

  it("says what to do without the encryption key", async () => {
    serve({ "GET /api/check-in-email": json({ ...off, key_configured: false }) });
    render(<CheckInEmailSettings />);

    expect(await screen.findByText(/need CHECK_IN_EMAIL_KEY in your .env file/)).toBeTruthy();
    expect(screen.queryByLabelText("SMTP host")).toBeNull();
  });

  it("says why a test email failed", async () => {
    serve({
      "GET /api/check-in-email": json(saved),
      "POST /api/check-in-email/test": json({ detail: "The test email couldn't be sent (SMTPAuthenticationError)." }, 502),
    });
    render(<CheckInEmailSettings />);

    fireEvent.click(await screen.findByRole("button", { name: "Send a test email" }));

    expect((await screen.findByRole("alert")).textContent).toContain("SMTPAuthenticationError");
  });
});

describe("CheckInEmailOffer", () => {
  it("offers email once, and opens Settings to set it up", async () => {
    const calls = serve({ "GET /api/check-in-email": json(off), "POST /api/check-in-email/offer-answered": json(saved) });
    const onSetUp = vi.fn();
    render(<CheckInEmailOffer onSetUp={onSetUp} />);

    expect((await screen.findByRole("region", { name: "Check-in email offer" })).textContent).toContain(
      "names no employers or Job Postings",
    );
    fireEvent.click(screen.getByRole("button", { name: "Set up email" }));

    await vi.waitFor(() => expect(onSetUp).toHaveBeenCalled());
    expect(window.location.hash).toBe("#check-in-email");
    expect(calls).toContain("POST /api/check-in-email/offer-answered");
    expect(screen.queryByRole("region", { name: "Check-in email offer" })).toBeNull();
  });

  it("doesn't offer again once answered", async () => {
    const calls = serve({ "GET /api/check-in-email": json({ ...off, offer_answered: true }) });
    render(<CheckInEmailOffer />);

    await vi.waitFor(() => expect(calls).toContain("GET /api/check-in-email"));
    expect(screen.queryByRole("region", { name: "Check-in email offer" })).toBeNull();
  });
});

describe("Unsubscribe", () => {
  it("turns Check-in emails off from the link", async () => {
    const calls = serve({ "POST /api/check-in-email/unsubscribe/abc": json(off) });
    render(<Unsubscribe token="abc" />);

    expect(await screen.findByText(/Check-in emails are off/)).toBeTruthy();
    expect(calls).toContain("POST /api/check-in-email/unsubscribe/abc");
  });
});
