import { useEffect, useState } from "react";
import { load, send } from "./api";
import { usePolling } from "./usePolling";
import type { ApiPath, Method } from "./api";
import type { ChangeEvent, ReactNode } from "react";
import { ConfirmDelete } from "./ConfirmDelete";
import { PageHeader } from "./Frame";
import { DeleteEverything, DeletionReportView } from "./DeleteEverything";
import type { DeletionReport } from "./DeleteEverything";
import { ACCENTS } from "./labels";
import type { AccentColour } from "./labels";

type Evidence = {
  id: number;
  text: string;
  origin: "resume" | "self_reported" | "github";
  confirmed: boolean;
};

export type ProfileData = {
  resume_filename: string | null;
  resume_text: string | null;
  extraction_status: "queued" | "done" | "failed" | null;
  name: string | null;
  contact: string | null;
  work_authorization: string | null;
  lives_in: string | null;
  education: string | null;
  languages: string[];
  seniority: string | null;
  roles: string[];
  work_type: string;
  min_pay: { currency: string | null; yearly: number | null; hourly: number | null }[];
  location_arrangements: string[];
  location_places: string[];
  search_window_days: number;
  accent_colour: AccentColour;
  // Headings for resume sections that fit no standard one.
  custom_sections: string[];
  // The person asked to add a photo of their own, since their resume has none.
  show_photo: boolean;
  has_photo: boolean;
  // The photo is the uploaded resume's own, used without asking.
  photo_from_resume: boolean;
  // Public repositories are read from this GitHub account.
  github_username: string | null;
  evidence: Evidence[];
  // Who would read a resume uploaded now, or null when no AI model can.
  resume_reader: { name: string; policy_url: string } | null;
};

type Form = {
  name: string;
  contact: string;
  work_authorization: string;
  lives_in: string;
  education: string;
  languages: string;
  seniority: string;
  roles: string;
  work_type: string;
  min_pay: PayRow[];
  location_arrangements: string[];
  location_places: string;
  search_window_days: string;
  accent_colour: AccentColour;
  custom_sections: string[];
  show_photo: boolean;
};

type PayRow = { currency: string; yearly: string; hourly: string };
// What the save sends: every Profile field except those the server fills or other actions change,
// so a new field is sent unless it's left out here on purpose.
type ProfilePayload = Omit<
  ProfileData,
  | "resume_filename"
  | "resume_text"
  | "extraction_status"
  | "has_photo"
  | "photo_from_resume"
  | "github_username"
  | "evidence"
  | "resume_reader"
>;

// As the server allows.
const MAX_CUSTOM_SECTIONS = 5;
const MAX_HEADING_LENGTH = 40;
const CURRENCIES = ["USD", "EUR", "GBP", "INR", "AUD", "CAD", "SGD", "MYR", "THB", "IDR", "PHP", "VND", "AED", "CHF", "JPY"];
const ARRANGEMENTS = [
  ["remote", "Remote"],
  ["hybrid", "Hybrid"],
  ["on_site", "On-site"],
] as const;

export function toForm(profile: ProfileData): Form {
  return {
    name: profile.name ?? "",
    contact: profile.contact ?? "",
    work_authorization: profile.work_authorization ?? "",
    lives_in: profile.lives_in ?? "",
    education: profile.education ?? "",
    languages: profile.languages.join(", "),
    seniority: profile.seniority ?? "",
    roles: profile.roles.join(", "),
    work_type: profile.work_type,
    min_pay: profile.min_pay.map((pay) => ({
      currency: pay.currency ?? "",
      yearly: pay.yearly?.toString() ?? "",
      hourly: pay.hourly?.toString() ?? "",
    })),
    location_arrangements: profile.location_arrangements,
    location_places: profile.location_places.join(", "),
    search_window_days: String(profile.search_window_days),
    accent_colour: profile.accent_colour,
    custom_sections: profile.custom_sections,
    show_photo: profile.show_photo,
  };
}

const list = (value: string) =>
  value
    .split(",")
    .map((item) => item.trim())
    .filter(Boolean);

// Shared by the save and its tests, so both read the form back the same way.
export function fromForm(form: Form): ProfilePayload {
  return {
    name: form.name.trim() || null,
    contact: form.contact.trim() || null,
    work_authorization: form.work_authorization.trim() || null,
    lives_in: form.lives_in.trim() || null,
    education: form.education.trim() || null,
    languages: list(form.languages),
    seniority: form.seniority || null,
    roles: list(form.roles),
    work_type: form.work_type,
    min_pay: form.min_pay
      .filter((pay) => pay.currency.trim() || pay.yearly.trim() || pay.hourly.trim())
      .map((pay) => ({
        currency: pay.currency.trim().toUpperCase() || null,
        yearly: pay.yearly.trim() ? Number(pay.yearly) : null,
        hourly: pay.hourly.trim() ? Number(pay.hourly) : null,
      })),
    location_arrangements: form.location_arrangements,
    location_places: list(form.location_places),
    search_window_days: Number(form.search_window_days) || 15,
    accent_colour: form.accent_colour,
    custom_sections: form.custom_sections.map((heading) => heading.trim()).filter(Boolean),
    show_photo: form.show_photo,
  };
}

function EvidenceRow({
  item,
  onChanged,
  onError,
}: {
  item: Evidence;
  onChanged: () => void;
  onError: (message: string) => void;
}) {
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(item.text);

  async function change(body: object) {
    const result = await send("PATCH", `/api/evidence/${item.id}`, body, "We couldn't save that change. Try again.");
    if (!result.ok) {
      onError(result.message);
      return;
    }
    setEditing(false);
    onChanged();
  }

  async function remove() {
    const result = await send("DELETE", `/api/evidence/${item.id}`, undefined, "We couldn't delete that Evidence. Try again.");
    if (!result.ok) {
      onError(result.message);
      return;
    }
    onChanged();
  }

  return (
    <li className="evidence-row">
      {editing ? (
        <>
          <textarea
            aria-label="Correct this item"
            className="input"
            rows={2}
            value={draft}
            onChange={(event) => setDraft(event.target.value)}
          />
          <div className="row">
            <button className="btn btn-small btn-primary" onClick={() => change({ text: draft })} disabled={!draft.trim()}>
              Save and confirm
            </button>
            <button className="btn btn-small" onClick={() => setEditing(false)}>
              Cancel
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="evidence-text">
            <span>{item.text}</span>
            <span className="tags">
              {item.origin === "github" && <span className="pill">GitHub</span>}
              {item.origin === "self_reported" ? (
                <span className="pill pill-cyan">Self-reported</span>
              ) : item.confirmed ? (
                <span className="pill pill-green">Confirmed</span>
              ) : (
                <span className="pill pill-amber">Not confirmed</span>
              )}
            </span>
          </div>
          <div className="row">
            {!item.confirmed && (
              <button className="btn btn-small btn-primary" onClick={() => change({ confirmed: true })}>
                Confirm
              </button>
            )}
            <button className="btn btn-small" onClick={() => setEditing(true)}>
              Edit
            </button>
            <ConfirmDelete question="Delete this Evidence item?" onConfirm={remove} />
          </div>
          {item.origin === "github" && item.text.includes("(no description)") && (
            <p className="small muted">This repository has no description. Edit this item to say what the project does.</p>
          )}
        </>
      )}
    </li>
  );
}

// Public GitHub repositories, read as unconfirmed Evidence items: the controls in What We Understood's header.
function GitHub({
  username,
  items,
  onChanged,
  onError,
}: {
  username: string | null;
  items: Evidence[];
  onChanged: (profile: ProfileData) => void;
  onError: (error: string) => void;
}) {
  const [typed, setTyped] = useState("");
  const [reading, setReading] = useState(false);
  const unconfirmed = items.filter((item) => !item.confirmed).length;

  async function changeGitHub(path: ApiPath, method: Method, failure: string, body?: object) {
    onError("");
    setReading(true);
    const result = await send<ProfileData>(method, path, body, failure);
    setReading(false);
    if (!result.ok) {
      onError(result.message);
      return;
    }
    setTyped("");
    onChanged(result.data);
  }

  return username ? (
    <div className="row github">
      <span className="small">
        Connected as <b>{username}</b>, {items.length} {items.length === 1 ? "repository" : "repositories"} read.
      </span>
      <button
        className="btn btn-small"
        disabled={reading}
        onClick={() => changeGitHub("/api/github/refresh", "POST", "We couldn't read GitHub. Try again.")}
      >
        {reading ? "Reading GitHub…" : "Refresh from GitHub"}
      </button>
      <ConfirmDelete
        label="Disconnect"
        question={`Disconnect GitHub? Its ${unconfirmed} unconfirmed ${unconfirmed === 1 ? "item is" : "items are"} deleted; confirmed ones stay.`}
        onConfirm={() => changeGitHub("/api/github", "DELETE", "We couldn't disconnect GitHub. Try again.")}
      />
    </div>
  ) : (
    <div className="row github">
      <label className="row small">
        GitHub username
        <input
          className="input github-input"
          value={typed}
          autoComplete="off"
          onChange={(event) => setTyped(event.target.value)}
        />
      </label>
      <button
        className="btn btn-small"
        disabled={reading || !typed.trim()}
        onClick={() => changeGitHub("/api/github", "POST", "We couldn't read GitHub. Try again.", { username: typed.trim() })}
      >
        {reading ? "Reading GitHub…" : "Connect"}
      </button>
    </div>
  );
}

// A Profile card, named by its heading, with anything that belongs beside the heading.
function Card({
  id,
  title,
  aside,
  children,
}: {
  id: string;
  title: string;
  aside?: ReactNode;
  children: ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="card stack profile-card">
      <div className="card-head">
        <h2 id={id}>{title}</h2>
        {aside}
      </div>
      {children}
    </section>
  );
}

export function Profile({ evidenceDraft = "" }: { evidenceDraft?: string }) {
  const [profile, setProfile] = useState<ProfileData | null>(null);
  const [form, setForm] = useState<Form | null>(null);
  const [newItem, setNewItem] = useState(evidenceDraft);
  const [error, setError] = useState("");
  const [saved, setSaved] = useState(false);
  const [confirmingAll, setConfirmingAll] = useState(false);
  const [deletion, setDeletion] = useState<DeletionReport | null>(null);
  // Changes after each upload, so the preview shows the new photo.
  const [photoVersion, setPhotoVersion] = useState(0);

  async function refresh(resetForm = false) {
    const loaded = await load<ProfileData>("/api/profile", "We couldn't load your Profile. Try refreshing the page.");
    if (!loaded.ok) {
      setError(loaded.message);
      return;
    }
    setProfile(loaded.data);
    if (resetForm) setForm(toForm(loaded.data));
  }

  useEffect(() => {
    refresh(true);
  }, []);

  const extracting = profile?.extraction_status === "queued";
  usePolling(extracting, () => refresh());

  // The chosen file, as an upload's form, or null when none was chosen.
  function fileBody(event: ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return null;
    const body = new FormData();
    body.append("file", file);
    return body;
  }

  // An action that refreshes the Profile whether or not it worked, showing any error.
  async function act(method: Method, path: ApiPath, failure: string) {
    const result = await send(method, path, undefined, failure);
    if (!result.ok) setError(result.message);
    refresh();
  }

  async function upload(event: ChangeEvent<HTMLInputElement>) {
    const body = fileBody(event);
    if (!body) return;
    setError("");
    const result = await send("POST", "/api/profile/resume", body, "We couldn't upload this file. Try again.");
    if (!result.ok) {
      setError(result.message);
      return;
    }
    refresh();
  }

  async function uploadPhoto(event: ChangeEvent<HTMLInputElement>) {
    const body = fileBody(event);
    if (!body) return;
    setError("");
    const result = await send("POST", "/api/profile/photo", body, "We couldn't use this photo. Try another.");
    if (!result.ok) setError(result.status === null ? "We couldn't upload this photo. Try again." : result.message);
    setPhotoVersion((version) => version + 1);
    refresh();
  }

  function removePhoto() {
    return act("DELETE", "/api/profile/photo", "We couldn't remove the photo. Try again.");
  }

  function readAgain() {
    setError("");
    return act("POST", "/api/profile/resume/read-again", "We couldn't start reading it again. Try again.");
  }

  function confirmAll() {
    setConfirmingAll(false);
    return act("POST", "/api/evidence/confirm-all", "We couldn't confirm your Evidence. Try again.");
  }

  const unconfirmed = profile?.evidence.filter((item) => !item.confirmed).length ?? 0;

  async function addEvidence() {
    const result = await send("POST", "/api/evidence", { text: newItem }, "We couldn't add this Evidence. Try again.");
    if (result.ok) {
      setNewItem("");
      refresh();
    } else {
      setError(result.message);
    }
  }

  async function save() {
    if (!form) return;
    setSaved(false);
    setError("");
    const result = await send(
      "PUT",
      "/api/profile",
      fromForm(form),
      "We couldn't save your Profile. Check the values and try again.",
    );
    if (result.ok) {
      setSaved(true);
      refresh(true);
    } else {
      setError(result.message);
    }
  }

  const set = (key: keyof Form) => (event: ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
    setForm((current) => current && { ...current, [key]: event.target.value });

  const setCustom = (change: (headings: string[]) => string[]) =>
    setForm((current) => current && { ...current, custom_sections: change(current.custom_sections) });

  function setPay(index: number, key: keyof PayRow, value: string) {
    setForm(
      (current) =>
        current && {
          ...current,
          min_pay: current.min_pay.map((pay, i) => (i === index ? { ...pay, [key]: value } : pay)),
        },
    );
  }

  function toggleArrangement(value: string) {
    setForm(
      (current) =>
        current && {
          ...current,
          location_arrangements: current.location_arrangements.includes(value)
            ? current.location_arrangements.filter((item) => item !== value)
            : [...current.location_arrangements, value],
        },
    );
  }

  // After Delete Everything there's nothing left to save, so the header stays with the report alone.
  if (deletion)
    return (
      <>
        <PageHeader view="profile" />
        <DeletionReportView report={deletion} />
      </>
    );

  return (
    <>
      <PageHeader
        view="profile"
        actions={
          <>
            {saved && <span className="small muted">Saved.</span>}
            <button className="btn btn-primary" onClick={save} disabled={!form}>
              Save Profile
            </button>
          </>
        }
      />
      {error && <p role="alert" className="banner banner-alert">{error}</p>}
      <div className="profile-grid">
        <div className="stack">
          <Card id="resume-heading" title="Your Resume">
            <label htmlFor="resume" className="field-label">
              Upload your resume (PDF or DOCX)
            </label>
            <input id="resume" type="file" accept=".pdf,.docx" onChange={upload} />
            {profile?.resume_reader ? (
              <p className="small muted">
                It's stored on your server. Its text is sent to {profile.resume_reader.name}, the provider of the AI
                model that proposes your Evidence. See{" "}
                <a href={profile.resume_reader.policy_url} target="_blank" rel="noreferrer">
                  {profile.resume_reader.name}'s data policy
                </a>
                .
              </p>
            ) : (
              profile && (
                <p className="small muted">
                  It's stored on your server. No AI model can read it right now, so nothing is sent and no Evidence is
                  proposed yet. Settings shows which models are in use, and you can add items yourself.
                </p>
              )
            )}
            {profile?.extraction_status === "failed" && (
              <div className="banner banner-warning">
                <p>
                  We couldn't read Evidence from your resume. Our AI model may be unavailable or out of credit. You can
                  still add items yourself.
                </p>
                <button className="btn btn-small" onClick={readAgain}>
                  Try reading it again
                </button>
              </div>
            )}
            {profile?.resume_text && (
              <>
                <p className="small mono">{profile.resume_filename}</p>
                <pre className="resume-text">{profile.resume_text}</pre>
              </>
            )}
          </Card>

          {form && (
            <Card id="facts-heading" title="Facts About You">
              <p className="small muted">Empty fields count as Unknown, never as a Hard Blocker.</p>
              <div className="field-grid">
                <div className="wide">
                  <label htmlFor="name" className="field-label">
                    Your name
                  </label>
                  <input id="name" className="input" value={form.name} onChange={set("name")} />
                </div>
                <div className="wide">
                  <label htmlFor="contact" className="field-label">
                    Contact line
                  </label>
                  <input
                    id="contact"
                    className="input"
                    placeholder="sam@example.com · +1 555 0100 · Remote, US"
                    value={form.contact}
                    onChange={set("contact")}
                  />
                  <p className="small muted">
                    Your name and contact line appear only in your downloaded resume and cover letter. They're never
                    sent to an AI model.
                  </p>
                </div>
                <div>
                  <label htmlFor="work-authorization" className="field-label">
                    Work authorization
                  </label>
                  <input
                    id="work-authorization"
                    className="input"
                    value={form.work_authorization}
                    onChange={set("work_authorization")}
                  />
                </div>
                <div>
                  <label htmlFor="lives-in" className="field-label">
                    Where you live
                  </label>
                  <input id="lives-in" className="input" value={form.lives_in} onChange={set("lives_in")} />
                </div>
                <div>
                  <label htmlFor="education" className="field-label">
                    Education
                  </label>
                  <input id="education" className="input" value={form.education} onChange={set("education")} />
                </div>
                <div>
                  <label htmlFor="languages" className="field-label">
                    Languages
                  </label>
                  <input id="languages" className="input" value={form.languages} onChange={set("languages")} />
                </div>
                <div>
                  <label htmlFor="seniority" className="field-label">
                    Seniority
                  </label>
                  <select id="seniority" className="input" value={form.seniority} onChange={set("seniority")}>
                    <option value="">Not set</option>
                    <option>Junior</option>
                    <option>Mid</option>
                    <option>Senior</option>
                    <option>Staff</option>
                  </select>
                </div>
                <div>
                  <label htmlFor="accent-colour" className="field-label">
                    Accent colour of your styled resume and cover letter
                  </label>
                  <select id="accent-colour" className="input" value={form.accent_colour} onChange={set("accent_colour")}>
                    {(Object.keys(ACCENTS) as AccentColour[]).map((colour) => (
                      <option key={colour} value={colour}>
                        {colour[0].toUpperCase() + colour.slice(1)}
                      </option>
                    ))}
                  </select>
                </div>
              </div>
              <fieldset className="profile-block">
                <legend>Your own resume sections</legend>
                <p className="small muted">
                  For what fits no standard section. They come after the standard sections and hold only lines your
                  Evidence supports.
                </p>
                {form.custom_sections.map((heading, index) => (
                  <div key={index} className="row">
                    <input
                      aria-label={`Resume section ${index + 1}`}
                      className="input grow"
                      maxLength={MAX_HEADING_LENGTH}
                      value={heading}
                      onChange={(event) =>
                        setCustom((headings) => headings.map((h, i) => (i === index ? event.target.value : h)))
                      }
                    />
                    <button
                      className="btn btn-small"
                      aria-label={`Remove ${heading || `resume section ${index + 1}`}`}
                      onClick={() => setCustom((headings) => headings.filter((_, i) => i !== index))}
                    >
                      Remove
                    </button>
                  </div>
                ))}
                {form.custom_sections.length < MAX_CUSTOM_SECTIONS && (
                  <button className="btn btn-small btn-ghost" onClick={() => setCustom((headings) => [...headings, ""])}>
                    Add a resume section
                  </button>
                )}
              </fieldset>
              <div className="profile-block">
                {profile?.photo_from_resume ? (
                  <p className="row small">
                    <img src={`/api/profile/photo?v=${photoVersion}`} alt="Your photo" className="round-photo" /> Your
                    resume's photo goes beside your name on your styled resume. It's never sent to an AI model.
                  </p>
                ) : (
                  <>
                    <label className="check">
                      <input
                        type="checkbox"
                        checked={form.show_photo}
                        onChange={(event) =>
                          setForm((current) => current && { ...current, show_photo: event.target.checked })
                        }
                      />
                      Add a photo to my resume
                    </label>
                    <p className="small muted">
                      Your resume has no photo. Add one to show it beside your name on your styled resume. It's never
                      sent to an AI model, and unticking this deletes it.
                    </p>
                    {form.show_photo && (
                      <div className="stack">
                        {profile?.has_photo && (
                          <div className="row">
                            <img src={`/api/profile/photo?v=${photoVersion}`} alt="Your photo" className="round-photo" />
                            <button className="btn btn-small" onClick={removePhoto}>
                              Remove photo
                            </button>
                          </div>
                        )}
                        <div>
                          <label htmlFor="photo" className="field-label">
                            Upload a photo
                          </label>
                          <input id="photo" type="file" accept="image/jpeg,image/png" onChange={uploadPhoto} />
                        </div>
                      </div>
                    )}
                  </>
                )}
              </div>
            </Card>
          )}
        </div>

        <div className="stack">
          <Card
            id="understood-heading"
            title="What We Understood"
            aside={
              profile && (
                <GitHub
                  username={profile.github_username}
                  items={profile.evidence.filter((item) => item.origin === "github")}
                  onChanged={setProfile}
                  onError={setError}
                />
              )
            }
          >
            <p className="small muted">
              Only public repositories are read, and nothing is ever written to GitHub. Each one becomes an item to
              confirm, edit or delete.
            </p>
            {extracting && <p className="small">Reading your resume…</p>}
            <p className="small muted">Only confirmed items are used to support what goes in your applications.</p>
            {unconfirmed > 0 &&
              (confirmingAll ? (
                <div className="confirm-box">
                  <p>Check every item first: confirmed items can be used in your applications.</p>
                  <div className="row">
                    <button className="btn btn-small btn-primary" onClick={confirmAll}>
                      I've read them. Confirm all {unconfirmed}
                    </button>
                    <button className="btn btn-small" onClick={() => setConfirmingAll(false)}>
                      Cancel
                    </button>
                  </div>
                </div>
              ) : (
                <button className="btn btn-small" onClick={() => setConfirmingAll(true)}>
                  Confirm all ({unconfirmed})
                </button>
              ))}
            <ul className="evidence-rows">
              {profile?.evidence.map((item) => (
                <EvidenceRow key={`${item.id}-${item.text}`} item={item} onChanged={() => refresh()} onError={setError} />
              ))}
            </ul>
            <label htmlFor="new-evidence" className="field-label">
              Add something your resume misses
            </label>
            <textarea
              id="new-evidence"
              className="input"
              rows={2}
              value={newItem}
              onChange={(event) => setNewItem(event.target.value)}
            />
            <button className="btn btn-small" onClick={addEvidence} disabled={!newItem.trim()}>
              Add as self-reported
            </button>
          </Card>

          {form && (
            <Card id="looking-heading" title="What You're Looking For">
              <div className="field-grid">
                <div className="wide">
                  <label htmlFor="roles" className="field-label">
                    Roles and keywords
                  </label>
                  <input id="roles" className="input" value={form.roles} onChange={set("roles")} />
                </div>
                <div className="wide">
                  <label htmlFor="work-type" className="field-label">
                    Work type
                  </label>
                  <select id="work-type" className="input" value={form.work_type} onChange={set("work_type")}>
                    <option value="employment_and_freelance">Employment and freelance</option>
                    <option value="employment">Employment only</option>
                    <option value="freelance">Freelance only</option>
                  </select>
                </div>
              </div>
              <fieldset className="profile-block">
                <legend>Minimum Pay (optional)</legend>
                <p className="small muted">
                  One row for each currency. Employment is compared with the yearly amount and freelance with the hourly
                  one. Postings in other currencies pass.
                </p>
                <datalist id="currencies">
                  {CURRENCIES.map((code) => (
                    <option key={code} value={code} />
                  ))}
                </datalist>
                {form.min_pay.map((pay, index) => (
                  <div key={index} className="pay-row">
                    <label>
                      <span className="field-label">Currency</span>
                      <input
                        className="input"
                        list="currencies"
                        maxLength={3}
                        size={4}
                        value={pay.currency}
                        onChange={(event) => setPay(index, "currency", event.target.value)}
                      />
                    </label>
                    <label>
                      <span className="field-label">Yearly, for employment</span>
                      <input
                        className="input"
                        inputMode="numeric"
                        value={pay.yearly}
                        onChange={(event) => setPay(index, "yearly", event.target.value)}
                      />
                    </label>
                    <label>
                      <span className="field-label">Hourly, for freelance</span>
                      <input
                        className="input"
                        inputMode="decimal"
                        value={pay.hourly}
                        onChange={(event) => setPay(index, "hourly", event.target.value)}
                      />
                    </label>
                    <button
                      type="button"
                      className="btn btn-small"
                      onClick={() =>
                        setForm((current) => current && { ...current, min_pay: current.min_pay.filter((_, i) => i !== index) })
                      }
                    >
                      Remove
                    </button>
                    {!pay.currency.trim() && (pay.yearly.trim() || pay.hourly.trim()) && (
                      <p role="alert" className="small pay-alert">
                        Choose the currency for this amount. Until then Filter doesn't use it.
                      </p>
                    )}
                  </div>
                ))}
                <button
                  type="button"
                  className="btn btn-small btn-ghost"
                  onClick={() =>
                    setForm(
                      (current) =>
                        current && { ...current, min_pay: [...current.min_pay, { currency: "", yearly: "", hourly: "" }] },
                    )
                  }
                >
                  Add a currency
                </button>
              </fieldset>
              <fieldset className="profile-block">
                <legend>Location Preference</legend>
                <div className="chips">
                  {ARRANGEMENTS.map(([value, label]) => (
                    <label key={value} className="chip chip-check">
                      <input
                        type="checkbox"
                        checked={form.location_arrangements.includes(value)}
                        onChange={() => toggleArrangement(value)}
                      />
                      {label}
                    </label>
                  ))}
                </div>
              </fieldset>
              <div className="field-grid">
                <div className="wide">
                  <label htmlFor="places" className="field-label">
                    Countries or cities you'd work in
                  </label>
                  <input id="places" className="input" value={form.location_places} onChange={set("location_places")} />
                  <p className="small muted">Separate items with commas.</p>
                </div>
                <div className="wide">
                  <label htmlFor="search-window" className="field-label">
                    Search Window, in days
                  </label>
                  <input
                    id="search-window"
                    className="input narrow-input"
                    type="number"
                    min={1}
                    max={15}
                    value={form.search_window_days}
                    onChange={set("search_window_days")}
                  />
                  <p className="small muted">Searches add postings published up to this many days ago, at most 15.</p>
                </div>
              </div>
            </Card>
          )}
        </div>
      </div>
      <DeleteEverything onDeleted={setDeletion} />
    </>
  );
}
