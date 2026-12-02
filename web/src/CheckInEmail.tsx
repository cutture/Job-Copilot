import { useEffect, useState } from "react";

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
  fetch("/api/check-in-email").then((response) => (response.ok ? response.json() : Promise.reject()));

const card = { border: "1px solid #ddd", borderRadius: 8, padding: "8px 12px", margin: "8px 0" };

async function detail(response: Response | null, fallback: string): Promise<string> {
  const body = await response?.json().catch(() => null);
  const found = body?.detail;
  if (typeof found === "string") return found;
  // A field the server refused says why.
  if (Array.isArray(found) && typeof found[0]?.msg === "string") return found[0].msg.replace(/^Value error, /, "");
  return fallback;
}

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

  async function send(path: string, method: string, failure: string, body?: object): Promise<boolean> {
    setError("");
    setStatus("");
    setBusy(true);
    const response = await fetch(path, {
      method,
      ...(body && { headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) }),
    }).catch(() => null);
    setBusy(false);
    if (!response?.ok) {
      setError(await detail(response, failure));
      return false;
    }
    show(await response.json());
    return true;
  }

  const save = () =>
    send("/api/check-in-email", "PUT", "We couldn't save your email settings. Try again.", {
      enabled: form.enabled,
      address: form.address,
      host: form.host,
      port: Number(form.port),
      username: form.username,
      password: form.password || null,
    });

  if (!settings) return error ? <p role="alert">{error}</p> : null;
  const field = (name: Exclude<keyof typeof form, "enabled">, label: string, type = "text") => (
    <label style={{ display: "block", marginTop: 4 }}>
      {label}{" "}
      <input
        type={type}
        value={form[name]}
        autoComplete="off"
        onChange={(event) => setForm({ ...form, [name]: event.target.value })}
      />
    </label>
  );

  return (
    <section id="check-in-email" aria-labelledby="check-in-email-heading" style={card}>
      <h3 id="check-in-email-heading" style={{ marginTop: 0 }}>
        Check-in email
      </h3>
      <p style={{ fontSize: 13 }}>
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
          <p>
            <b>{settings.enabled ? "On" : "Off"}</b>
            {settings.last_sent_at && ` · last sent ${new Date(settings.last_sent_at).toLocaleDateString()}`}
          </p>
          <label style={{ display: "block" }}>
            <input
              type="checkbox"
              checked={form.enabled}
              onChange={(event) => setForm({ ...form, enabled: event.target.checked })}
            />{" "}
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
          <p style={{ fontSize: 13 }}>
            Gmail and Outlook need an app password, not your usual one. It's stored encrypted, and only ever sent to
            your SMTP host over an encrypted connection.
          </p>
          <button disabled={busy} onClick={save}>
            Save
          </button>{" "}
          <button
            disabled={busy || !settings.password_saved}
            onClick={async () => {
              if (await send("/api/check-in-email/test", "POST", "The test email couldn't be sent. Try again."))
                setStatus(`A test email was sent to ${settings.address}.`);
            }}
          >
            Send a test email
          </button>{" "}
          {(settings.address || settings.password_saved) && (
            <button
              disabled={busy}
              onClick={() =>
                send("/api/check-in-email", "DELETE", "We couldn't remove your email settings. Try again.")
              }
            >
              Remove email settings
            </button>
          )}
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
    await fetch("/api/check-in-email/offer-answered", { method: "POST" }).catch(() => null);
    if (setUp) {
      window.location.hash = "check-in-email";
      onSetUp?.();
    }
  }

  if (!show) return null;
  return (
    <section aria-label="Check-in email offer" style={{ ...card, background: "#e3edff" }}>
      Want a Check-in email after 14 days? It goes only to you, through your own email account, and names no
      employers or Job Postings. <button onClick={() => answer(true)}>Set up email</button>{" "}
      <button onClick={() => answer(false)}>No thanks</button>
    </section>
  );
}

// The page an email's unsubscribe link opens.
export function Unsubscribe({ token }: { token: string }) {
  const [message, setMessage] = useState("Turning off Check-in emails…");
  useEffect(() => {
    fetch(`/api/check-in-email/unsubscribe/${encodeURIComponent(token)}`, { method: "POST" })
      .then(async (response) =>
        setMessage(
          response.ok
            ? "Check-in emails are off. You can turn them on again in Settings."
            : await detail(response, "We couldn't turn off Check-in emails. Try the link again."),
        ),
      )
      .catch(() => setMessage("We couldn't reach Job Copilot. Start it, then try the link again."));
  }, [token]);
  return (
    <main style={{ maxWidth: 640, margin: "40px auto", fontFamily: "system-ui, sans-serif" }}>
      <h1>Job Copilot</h1>
      <p role="status">{message}</p>
      <a href="/">Open Job Copilot</a>
    </main>
  );
}
