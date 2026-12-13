import { useEffect, useState } from "react";
import { load, send } from "./api";
import type { ApiPath, Method } from "./api";

type EmailSettings = {
  key_configured: boolean;
  enabled: boolean;
  address: string | null;
  host: string | null;
  port: number | null;
  username: string | null;
  // The password itself never comes back from the server.
  password_saved: boolean;
  // False when the saved password can't be decrypted, as after CHECK_IN_EMAIL_KEY changes.
  password_readable: boolean;
  offer_answered: boolean;
  last_sent_at: string | null;
};

const loadSettings = (): Promise<EmailSettings> =>
  load<EmailSettings>("/api/check-in-email", "We couldn't load your Check-in email settings. Try refreshing the page.").then((result) => (result.ok ? result.data : Promise.reject()));

// Settings: opt-in Check-in emails through the person's own SMTP account.
export function CheckInEmailSettings() {
  const [settings, setSettings] = useState<EmailSettings | null>(null);
  const [form, setForm] = useState({ enabled: false, address: "", host: "", port: "587", username: "", password: "" });
  const [error, setError] = useState("");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);

  function show(found: EmailSettings) {
    setSettings(found);
    setForm({
      enabled: found.enabled,
      address: found.address ?? "",
      host: found.host ?? "",
      port: String(found.port ?? 587),
      username: found.username ?? "",
      password: "",
    });
  }

  useEffect(() => {
    loadSettings()
      .then((found) => {
        show(found);
        // "Set up email" on the offer opens Settings at this section.
        if (window.location.hash === "#check-in-email")
          requestAnimationFrame(() => document.getElementById("check-in-email")?.scrollIntoView?.());
      })
      .catch(() => setError("We couldn't load your Check-in email settings. Try refreshing the page."));
  }, []);

  async function changeSettings(
    path: ApiPath,
    method: Method,
    failure: string,
    body?: object,
  ): Promise<boolean> {
    setError("");
    setStatus("");
    setBusy(true);
    const result = await send<EmailSettings>(method, path, body, failure);
    setBusy(false);
    if (!result.ok) {
      setError(result.message);
      return false;
    }
    show(result.data);
    return true;
  }

  const save = () =>
    changeSettings("/api/check-in-email", "PUT", "We couldn't save your email settings. Try again.", {
      enabled: form.enabled,
      address: form.address,
      host: form.host,
      port: Number(form.port),
      username: form.username,
      password: form.password || null,
    });

  if (!settings) return error ? <p role="alert">{error}</p> : null;
  const field = (name: Exclude<keyof typeof form, "enabled">, label: string, type = "text") => (
    <label>
      <span className="field-label">{label}</span>
      <input
        className="input"
        type={type}
        value={form[name]}
        autoComplete="off"
        onChange={(event) => setForm({ ...form, [name]: event.target.value })}
      />
    </label>
  );

  return (
    <section id="check-in-email" aria-labelledby="check-in-email-heading" className="card stack settings-card">
      <div className="card-head">
        <h2 id="check-in-email-heading">Check-in Email</h2>
        {settings.key_configured && (
          <span className={settings.enabled ? "pill pill-green" : "pill"}>{settings.enabled ? "On" : "Off"}</span>
        )}
      </div>
      <p className="small muted">
        A weekly reminder at most, when Applications you Submitted over 14 days ago have no Outcome. It goes only to
        your own address, through your own email account, and names no employers or Job Postings. Job Copilot never reads
        your mailbox. Without it, the Check-in on Job Postings still works.
      </p>
      {!settings.key_configured ? (
        <p>
          Check-in emails need CHECK_IN_EMAIL_KEY in your .env file, to encrypt your email password. .env.example
          shows how to make one; then restart Job Copilot.
        </p>
      ) : (
        <>
          {settings.last_sent_at && (
            <p className="small muted">Last sent {new Date(settings.last_sent_at).toLocaleDateString()}</p>
          )}
          <label className="check">
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
            />
            Send Check-in emails
          </label>
          {settings.password_saved && !settings.password_readable && (
            <p role="alert">
              Your saved email password can't be read, probably because CHECK_IN_EMAIL_KEY changed. Type it again and
              save. Nothing is sent until you do.
            </p>
          )}
          {field("address", "Your email address")}
          {field("host", "SMTP host")}
          {field("port", "Port (587 for STARTTLS, 465 for SSL)", "number")}
          {field("username", "Username")}
          {field(
            "password",
            settings.password_saved ? "Password (saved; type a new one to replace it)" : "Password",
            "password",
          )}
          <p className="small muted">
            Gmail and Outlook need an app password, not your usual one. It's stored encrypted, and only ever sent to
            your SMTP host over an encrypted connection.
          </p>
          <div className="row">
            <button className="btn btn-primary" disabled={busy} onClick={save}>
              Save
            </button>
            <button
              className="btn"
              disabled={busy || !settings.password_saved}
              onClick={async () => {
                if (await changeSettings("/api/check-in-email/test", "POST", "The test email couldn't be sent. Try again."))
                  setStatus(`A test email was sent to ${settings.address}.`);
              }}
            >
              Send a test email
            </button>
            {(settings.address || settings.password_saved) && (
              <button
                className="btn btn-danger"
                disabled={busy}
                onClick={() =>
                  changeSettings("/api/check-in-email", "DELETE", "We couldn't remove your email settings. Try again.")
                }
              >
                Remove email settings
              </button>
            )}
          </div>
        </>
      )}
      {status && <p role="status">{status}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}

// Shown once, after the person first marks an Application as Submitted.
export function CheckInEmailOffer({ onSetUp }: { onSetUp?: () => void }) {
  const [show, setShow] = useState(false);
  useEffect(() => {
    loadSettings()
      .then((found) => setShow(!found.offer_answered && !found.enabled))
      .catch(() => {});
  }, []);

  async function answer(setUp: boolean) {
    setShow(false);
    await send("POST", "/api/check-in-email/offer-answered", undefined, "We couldn't save your answer. Try again.");
    if (setUp) {
      window.location.hash = "check-in-email";
      onSetUp?.();
    }
  }

  if (!show) return null;
  return (
    <section aria-label="Check-in email offer" className="banner banner-info">
      Want a Check-in email after 14 days? It goes only to you, through your own email account, and names no
      employers or Job Postings.{" "}
      <button className="btn btn-small" onClick={() => answer(true)}>
        Set up email
      </button>{" "}
      <button className="btn btn-small" onClick={() => answer(false)}>
        No thanks
      </button>
    </section>
  );
}

// The page an email's unsubscribe link opens.
export function Unsubscribe({ token }: { token: string }) {
  const [message, setMessage] = useState("Turning off Check-in emails…");
  useEffect(() => {
    send(
      "POST",
      `/api/check-in-email/unsubscribe/${encodeURIComponent(token)}`,
      undefined,
      "We couldn't turn off Check-in emails. Try the link again.",
    ).then((result) =>
      setMessage(
        result.ok
          ? "Check-in emails are off. You can turn them on again in Settings."
          : result.status === null
            ? "We couldn't reach Job Copilot. Start it, then try the link again."
            : result.message,
      ),
    );
  }, [token]);
  return (
    <main className="unsubscribe">
      <section className="card stack">
        <p className="eyebrow">Job Copilot · Check-in Email</p>
        <h1>Job Copilot</h1>
        <p role="status">{message}</p>
        <a className="btn btn-primary" href="/">
          Open Job Copilot
        </a>
      </section>
    </main>
  );
}
