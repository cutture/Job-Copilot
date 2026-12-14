import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import { CheckInEmailOffer, CheckInEmailSettings, Unsubscribe } from "./CheckInEmail";
import { fakeApi } from "./test/fakeApi";
import { watchScrolls } from "./test/scrolls";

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

// An answer with a status other than 200.
const withStatus = (body: object, status: number) => new Response(JSON.stringify(body), { status });

describe("CheckInEmailSettings", () => {
  it("is off by default and saves the account to turn it on", async () => {
    const { calls } = fakeApi({ "GET /api/check-in-email": off, "PUT /api/check-in-email": saved });
    render(<CheckInEmailSettings />);

    expect(await screen.findByText("Off")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Your email address"), { target: { value: "person@example.com" } });
    fireEvent.change(screen.getByLabelText("SMTP host"), { target: { value: "smtp.example.com" } });
    fireEvent.change(screen.getByLabelText("Username"), { target: { value: "person@example.com" } });
    fireEvent.change(screen.getByLabelText("Password"), { target: { value: "invented" } });
    fireEvent.click(screen.getByLabelText("Send Check-in emails"));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("On")).toBeTruthy();
    expect(calls).toContainEqual({
      method: "PUT",
      url: "/api/check-in-email",
      body: {
        enabled: true,
        address: "person@example.com",
        host: "smtp.example.com",
        port: 587,
        username: "person@example.com",
        password: "invented",
      },
    });
    // The saved password is never shown back.
    expect((screen.getByLabelText(/^Password/) as HTMLInputElement).value).toBe("");
  });

  it("asks for the password again when the key changed", async () => {
    fakeApi({ "GET /api/check-in-email": { ...saved, password_readable: false } });
    render(<CheckInEmailSettings />);

    expect((await screen.findByRole("alert")).textContent).toContain("Type it again and save");
  });

  it("says what to do without the encryption key", async () => {
    fakeApi({ "GET /api/check-in-email": { ...off, key_configured: false } });
    render(<CheckInEmailSettings />);

    expect(await screen.findByText(/need CHECK_IN_EMAIL_KEY in your .env file/)).toBeTruthy();
    expect(screen.queryByLabelText("SMTP host")).toBeNull();
  });

  it("says why a test email failed", async () => {
    fakeApi({
      "GET /api/check-in-email": saved,
      "POST /api/check-in-email/test": withStatus({ detail: "The test email couldn't be sent (SMTPAuthenticationError)." }, 502),
    });
    render(<CheckInEmailSettings />);

    fireEvent.click(await screen.findByRole("button", { name: "Send a test email" }));

    expect((await screen.findByRole("alert")).textContent).toContain("SMTPAuthenticationError");
  });
});

describe("CheckInEmailSettings when asked to show itself", () => {
  it("scrolls into view once its settings load", async () => {
    const scrolled = watchScrolls();
    fakeApi({ "GET /api/check-in-email": off });
    render(<CheckInEmailSettings scrollTo />);

    await vi.waitFor(() => expect(scrolled).toEqual(["check-in-email"]));
  });

  it("stays where it is when not asked", async () => {
    const scrolled = watchScrolls();
    fakeApi({ "GET /api/check-in-email": off });
    render(<CheckInEmailSettings />);

    await screen.findByRole("heading", { name: "Check-in email" });
    await new Promise((resolve) => requestAnimationFrame(resolve));
    expect(scrolled).toEqual([]);
  });
});

describe("CheckInEmailOffer", () => {
  it("offers email once, and opens Settings to set it up", async () => {
    const { calls } = fakeApi({ "GET /api/check-in-email": off, "POST /api/check-in-email/offer-answered": saved });
    const onSetUp = vi.fn();
    render(<CheckInEmailOffer onSetUp={onSetUp} />);

    expect((await screen.findByRole("region", { name: "Check-in email offer" })).textContent).toContain(
      "names no employers or Job Postings",
    );
    fireEvent.click(screen.getByRole("button", { name: "Set up email" }));

    await vi.waitFor(() => expect(onSetUp).toHaveBeenCalled());
    // The shell is told where to go; the address isn't used to steer it.
    expect(window.location.hash).toBe("");
    expect(calls).toContainEqual({ method: "POST", url: "/api/check-in-email/offer-answered", body: undefined });
    expect(screen.queryByRole("region", { name: "Check-in email offer" })).toBeNull();
  });

  it("doesn't offer again once answered", async () => {
    const { calls } = fakeApi({ "GET /api/check-in-email": { ...off, offer_answered: true } });
    render(<CheckInEmailOffer />);

    await vi.waitFor(() => expect(calls).toContainEqual({ method: "GET", url: "/api/check-in-email", body: undefined }));
    expect(screen.queryByRole("region", { name: "Check-in email offer" })).toBeNull();
  });
});

describe("Unsubscribe", () => {
  it("turns Check-in emails off from the link", async () => {
    const { calls } = fakeApi({ "POST /api/check-in-email/unsubscribe/abc": off });
    render(<Unsubscribe token="abc" />);

    expect(await screen.findByText(/Check-in emails are off/)).toBeTruthy();
    expect(calls).toContainEqual({ method: "POST", url: "/api/check-in-email/unsubscribe/abc", body: undefined });
  });
});
