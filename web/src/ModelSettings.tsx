import { useEffect, useState } from "react";
import { load, send } from "./api";
import type { ReactNode } from "react";

type Settings = {
  mode: "paid" | "free";
  // Why free models are in use, when they are.
  note: string | null;
  groq_zdr_confirmed: boolean;
  personal_work_waits: boolean;
};

// The AI Models & Privacy card: which models are in use, each step's model (passed in), and Groq's Zero Data Retention.
export function ModelSettings({ children }: { children?: ReactNode }) {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    load<Settings>("/api/model-settings", "We couldn't load your model settings. Try refreshing the page.").then(
      (result) => (result.ok ? setSettings(result.data) : setError(result.message)),
    );
  }, []);

  async function confirmZdr(confirmed: boolean) {
    const result = await send<Settings>(
      "PUT",
      "/api/model-settings/groq-zdr",
      { confirmed },
      "We couldn't save that. Try again.",
    );
    if (result.ok) setSettings(result.data);
    else setError(result.message);
  }

  // The step models it holds come from their own call, so they show even when this one fails.
  return (
    <section aria-labelledby="models-heading" className="card stack settings-card">
      <div className="card-head">
        <h2 id="models-heading">AI Models &amp; Privacy</h2>
        {/* Only what the person confirmed: the card never claims more than that. */}
        {settings?.groq_zdr_confirmed && <span className="pill pill-green">Groq Zero Data Retention on</span>}
      </div>
      {settings && <p>{settings.note ?? "Claude Haiku is in use for your Profile, ratings and Application Packs."}</p>}
      {children}
      {settings && (
        <>
          {settings.personal_work_waits && (
            <p role="alert">
              Ratings and Application Packs wait until a free model may receive your data. Tick the box below, or add
              Cloudflare keys to your .env file.
            </p>
          )}
          <label className="check">
            <input
              type="checkbox"
              checked={settings.groq_zdr_confirmed}
              onChange={(event) => confirmZdr(event.target.checked)}
            />
            I've turned on Zero Data Retention in Groq, so Groq may receive my data when free models are in use
          </label>
          <p className="small muted">
            Your data goes only to models that don't train on it:{" "}
            <a href="https://www.anthropic.com/legal/commercial-terms" target="_blank" rel="noreferrer">
              Anthropic's data policy
            </a>
            ,{" "}
            <a href="https://console.groq.com/docs/your-data" target="_blank" rel="noreferrer">
              Groq's data controls
            </a>{" "}
            and{" "}
            <a href="https://developers.cloudflare.com/workers-ai/platform/privacy/" target="_blank" rel="noreferrer">
              Cloudflare's data policy
            </a>
            .
          </p>
        </>
      )}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
