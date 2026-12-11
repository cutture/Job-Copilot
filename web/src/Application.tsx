import { createContext, useContext, useEffect, useState } from "react";
import type { CSSProperties, ReactNode } from "react";
import { download, load, send } from "./api";
import { usePolling } from "./usePolling";
import type { Method } from "./api";
import { CheckInEmailOffer } from "./CheckInEmail";
import { ConfirmDelete } from "./ConfirmDelete";
import { FormAnswers } from "./FormAnswers";
import { ACCENTS, KINDS as REQUIREMENT_KINDS, OUTCOMES, PHOTO_STYLE, RESULTS, dollars, splitDates } from "./labels";
import type { AccentColour, Kind, Outcome, Result } from "./labels";

type EvidenceRef = {
  text: string;
  origin: "resume" | "self_reported" | "github" | "profile";
  // Deleted after this Pack was Submitted; the Pack stays as it was sent.
  deleted?: boolean;
  // The Evidence item's ID; null for a Profile fact.
  id?: number | null;
};
// kept: kept with Keep Anyway, so it has no Evidence; labelled here, never in the files.
type Claim = { text: string; evidence: EvidenceRef[]; kept?: boolean };
// One of the Application's Requirements and the Evidence its Result rests on.
type Requirement = {
  requirement: string;
  kind: Kind;
  result: Result;
  evidence_ids: number[];
  // The Profile field that decides it, such as a Hard Blocker; no Claim answers those.
  profile_field?: string | null;
};
type RemovedClaim = {
  text: string;
  kind: "stretched" | "invented" | "unchecked" | "with_heading" | "evidence_deleted";
  reason: string;
  next_step: string;
  // Its draft ID, which its actions use; null on Packs written before drafts were saved.
  id: string | null;
  // Kept with Keep Anyway, so it's in the resume or cover letter too.
  kept: boolean;
  // Why Keep Anyway isn't offered, or null when it is.
  cant_keep: string | null;
  // Whether Check again could bring it back once Evidence is added.
  can_check: boolean;
};
type Role = { heading: Claim; lines: Claim[] };
// Experience holds roles; every other kind holds Claims.
type SectionKind =
  | "summary"
  | "skills"
  | "experience"
  | "education"
  | "qualifications"
  | "affiliations"
  | "certifications"
  | "custom";
type Group = { heading: Claim; claims: Claim[] };
type Section = { kind: SectionKind; heading: string; claims: Claim[]; groups: Group[]; roles: Role[] };
type CountedRequirement = {
  requirement: string;
  kind: Exclude<Kind, "hard_blocker">;
  result: Result;
  // Whether the resume cites Evidence the Result rests on; null for Missing or Unknown.
  in_resume: boolean | null;
};
type Pack = {
  version: number;
  status: "generating" | "waiting" | "ready";
  warning: string | null;
  model: string | null;
  resume: { sections: Section[] } | null;
  cover_letter: { paragraphs: Claim[][] } | null;
  removed_claims: RemovedClaim[] | null;
  // For information only: nothing that writes or renders the Pack uses it.
  coverage: { score: number; counted: CountedRequirement[] } | null;
  requirements: Requirement[] | null;
  // Made while evals are failing; it blocks nothing.
  extra_care: boolean;
  // The Change Requests this version was written with, oldest first.
  change_requests: string[];
  // Whether there's an earlier version to go back to.
  has_previous: boolean;
  // What a new version should cost, from this Application's versions so far.
  estimate_usd: string | null;
  // The longest Change Request, in characters.
  change_request_limit: number;
};
export type ApplicationData = {
  id: string;
  title: string;
  employer: string | null;
  source: string;
  apply_url: string | null;
  reviewed: boolean;
  submitted_at: string | null;
  outcome: Outcome | null;
  cost_usd: string;
  // From the Profile; both files start with them and the letter is signed with the name.
  name: string | null;
  contact: string | null;
  accent_colour: AccentColour;
  // A photo goes on the styled resume, served by the Profile.
  has_photo: boolean;
  // None once the person deletes it.
  pack: Pack | null;
};
type Signature = Pick<ApplicationData, "name" | "contact" | "has_photo">;
export type Pair = "styled" | "plain";
type Props<T> = { signature: Signature; pair: Pair; accent: AccentColour } & T;

// A white page, as the files print: the styled pair in the files' sans-serif font, the plain pair in serif.
const pageClass = (pair: Pair) => `doc-page doc-${pair}`;

const sectionHeading: CSSProperties = { margin: "12px 0 2px", borderBottom: "1px solid #52606d", fontSize: 14 };
// How the panel labels each Evidence item, and where it came from.
const ORIGINS = {
  resume: { badge: "Direct Evidence", from: "Your resume" },
  self_reported: { badge: "Self-reported", from: "A Profile entry you wrote" },
  github: { badge: "GitHub", from: "Your public GitHub repositories" },
  profile: { badge: "Your Profile", from: "Your Profile's details" },
};

// The Claim open in the Evidence panel, and how a Claim in the documents opens it.
const ClaimPicker = createContext<{ selected: Claim | null; select: (claim: Claim) => void } | null>(null);

// A Claim with Evidence, underlined on screen only; label is a heading without its dates.
function ClaimText({ claim, label = claim.text }: { claim: Claim; label?: string }) {
  const picker = useContext(ClaimPicker);
  if (claim.kept) return <Kept text={label} />;
  if (!picker || claim.evidence.length === 0) return <>{label}</>;
  return (
    <ClaimLink selected={picker.selected === claim} onClick={() => picker.select(claim)}>
      {label}
    </ClaimLink>
  );
}

// A span rather than a button, so a Claim that wraps stays inline text, its bullet beside it.
// selected is left out where a Claim only opens, rather than shows which one is open.
function ClaimLink({ selected, onClick, children }: { selected?: boolean; onClick: () => void; children: string }) {
  return (
    <span
      role="button"
      tabIndex={0}
      aria-pressed={selected}
      onClick={onClick}
      onKeyDown={(event) => {
        if (event.key !== "Enter" && event.key !== " ") return;
        event.preventDefault();
        onClick();
      }}
      style={{
        borderBottom: "1px dotted #1f5fbf",
        background: selected ? "#e3edff" : undefined,
        cursor: "pointer",
      }}
    >
      {children}
    </span>
  );
}

const keptBadge: CSSProperties = {
  fontFamily: "system-ui, sans-serif",
  fontSize: 11,
  background: "#fdecea",
  color: "#8a1c12",
  borderRadius: 4,
  padding: "0 4px",
  marginLeft: 4,
  whiteSpace: "nowrap",
};

// A kept Claim, labelled on screen only.
function Kept({ text }: { text: string }) {
  return (
    <>
      {text}
      <span style={keptBadge}>Kept by you</span>
    </>
  );
}

// Claims run together, as a summary, a skills line or a letter paragraph is written.
function Joined({ claims, separator }: { claims: Claim[]; separator: string }) {
  return (
    <>
      {claims.map((claim, position) => (
        <span key={position}>
          {position > 0 && separator}
          <ClaimText claim={claim} />
        </span>
      ))}
    </>
  );
}
const KINDS = {
  stretched: "Stretched",
  invented: "No Evidence",
  unchecked: "Not checked",
  evidence_deleted: "Evidence deleted",
  with_heading: "Removed with its job heading",
};

const loadApplication = (id: string) =>
  load<ApplicationData>(`/api/applications/${id}`, "We couldn't load this Application. Try refreshing the page.");

// The top of both files, as they download: the styled pair's name is two-tone, its surname and
// a thin rule in the accent colour.
function Header({ signature: { name, contact }, pair, accent, photo = false }: Props<{ photo?: boolean }>) {
  const colour = ACCENTS[accent].text;
  if (pair === "plain") {
    return (
      <>
        {name && <b style={{ display: "block" }}>{name}</b>}
        {contact && <div>{contact}</div>}
      </>
    );
  }
  const split = name ? name.lastIndexOf(" ") : -1;
  return (
    <div style={{ textAlign: "center" }}>
      {(name || photo) && (
        <div style={{ fontSize: 24, fontWeight: 700, fontFamily: "Calibri, sans-serif" }}>
          {photo && <img src="/api/profile/photo" alt="Your photo" style={{ ...PHOTO_STYLE, marginRight: 8 }} />}
          {name && split > 0 && <span style={{ color: "#333333" }}>{name.slice(0, split + 1)}</span>}
          {name && <span style={{ color: colour }}>{name.slice(split + 1)}</span>}
        </div>
      )}
      {contact && <div style={{ borderBottom: `1px solid ${colour}`, paddingBottom: 2 }}>{contact}</div>}
    </div>
  );
}

function Heading({ text, pair, accent }: { text: string; pair: Pair; accent: AccentColour }) {
  if (pair === "plain") return <h4 style={sectionHeading}>{text}</h4>;
  const { text: colour, band } = ACCENTS[accent];
  return (
    <h4
      style={{
        ...sectionHeading,
        color: colour,
        background: band,
        borderBottom: `1px solid ${colour}`,
        textAlign: "center",
        textTransform: "uppercase",
      }}
    >
      {text}
    </h4>
  );
}

// Skills as the files set them: two columns of bullets when styled, one line when plain.
function Skills({ skills, styled }: { skills: Claim[]; styled: boolean }) {
  return styled ? (
    <ul style={{ columns: 2, margin: "4px 0", paddingLeft: 20 }}>
      {skills.map((skill) => (
        <li key={skill.text}>
          <ClaimText claim={skill} />
        </li>
      ))}
    </ul>
  ) : (
    <div>
      <Joined claims={skills} separator=", " />
    </div>
  );
}

function Resume({ resume, signature, pair, accent }: Props<{ resume: NonNullable<Pack["resume"]> }>) {
  const styled = pair === "styled";
  return (
    <div className={pageClass(pair)} aria-label="Resume">
      <Header signature={signature} pair={pair} accent={accent} photo={signature.has_photo} />
      {resume.sections.map((section, position) => (
        <div key={`${section.kind}-${position}`}>
          <Heading text={section.heading} pair={pair} accent={accent} />
          {section.kind === "summary" ? (
            <div>
              <Joined claims={section.claims} separator=" " />
            </div>
          ) : section.kind === "skills" ? (
            <>
              {section.claims.length > 0 && <Skills skills={section.claims} styled={styled} />}
              {section.groups.map((group) => (
                <div key={group.heading.text}>
                  <b>
                    <ClaimText claim={group.heading} />
                    {!styled && ": "}
                  </b>
                  {styled ? <Skills skills={group.claims} styled /> : <Joined claims={group.claims} separator=", " />}
                </div>
              ))}
            </>
          ) : (
            section.claims.map((claim) => (
              <div key={claim.text}>
                <ClaimText claim={claim} />
              </div>
            ))
          )}
          {section.roles.map((role) => {
            const [title, dates] = styled ? splitDates(role.heading.text) : [role.heading.text, null];
            return (
              <div key={role.heading.text}>
                <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
                  <b>
                    <ClaimText claim={role.heading} label={title} />
                  </b>
                  {dates && <span>{dates}</span>}
                </div>
                <ul style={{ margin: "4px 0", paddingLeft: 20 }}>
                  {role.lines.map((line) => (
                    <li key={line.text}>
                      <ClaimText claim={line} />
                    </li>
                  ))}
                </ul>
              </div>
            );
          })}
        </div>
      ))}
    </div>
  );
}

function CoverLetter({ letter, signature, pair, accent }: Props<{ letter: NonNullable<Pack["cover_letter"]> }>) {
  return (
    <div className={pageClass(pair)} aria-label="Cover letter">
      <Header signature={signature} pair={pair} accent={accent} />
      {letter.paragraphs.map((paragraph) => (
        <p key={paragraph.map((sentence) => sentence.text).join(" ")}>
          <Joined claims={paragraph} separator=" " />
        </p>
      ))}
      {signature.name && <p>{signature.name}</p>}
    </div>
  );
}

function allClaims(pack: Pack): Claim[] {
  return [
    ...pack.resume!.sections.flatMap((section) => [
      ...section.claims,
      ...section.groups.flatMap((group) => [group.heading, ...group.claims]),
      ...section.roles.flatMap((role) => [role.heading, ...role.lines]),
    ]),
    ...pack.cover_letter!.paragraphs.flat(),
  ].filter((claim) => claim.evidence.length > 0);
}

function answers(requirement: Requirement, item: EvidenceRef): boolean {
  return item.id != null && requirement.evidence_ids.includes(item.id);
}

const TABS = { evidence: "Evidence", coverage: "Requirement coverage" } as const;
type View = keyof typeof TABS;

// Beside the documents: the Evidence behind the Claim picked in them, or how the Pack answers
// each of the posting's Requirements.
function EvidencePanel({ pack, onAddToProfile }: { pack: Pack; onAddToProfile?: (draft: string) => void }) {
  const [view, setView] = useState<View>("evidence");
  const { selected, select } = useContext(ClaimPicker)!;
  const requirements = pack.requirements ?? [];
  const claims = allClaims(pack);
  // Packs written before Evidence IDs were kept can't link a Claim to a Requirement.
  const linked = claims.some((claim) => claim.evidence.some((item) => item.id != null));
  const inResume = new Map((pack.coverage?.counted ?? []).map((r) => [r.requirement, r.in_resume]));
  return (
    <section className="card evidence-panel" aria-label="Evidence panel">
      <div role="tablist" className="tabs">
        {(Object.keys(TABS) as View[]).map((key) => (
          <button
            key={key}
            id={`tab-${key}`}
            role="tab"
            className="tab"
            aria-selected={view === key}
            aria-controls={`panel-${key}`}
            tabIndex={view === key ? 0 : -1}
            onClick={() => setView(key)}
          >
            {TABS[key]}
          </button>
        ))}
      </div>
      {view === "evidence" ? (
        <div role="tabpanel" id="panel-evidence" aria-labelledby="tab-evidence">
          <p className="muted small">
            Click any underlined Claim in the resume or cover letter to see its Evidence. Underlining appears only
            here, never in your files.
          </p>
          {selected && (
            <>
              <p className="card-label">Selected Claim</p>
              <b className="selected-claim">{selected.text}</b>
              {selected.evidence.map((item, position) => {
                const answered = requirements.filter((r) => answers(r, item));
                return (
                  <div key={position} className="evidence-item">
                    <span className="pill pill-green">{ORIGINS[item.origin].badge}</span>
                    {item.deleted && <strong> (Evidence deleted)</strong>}
                    <div className="muted">From: {ORIGINS[item.origin].from}</div>
                    <div className="quote">Quote: “{item.text}”</div>
                    <div className="muted">
                      Answers:{" "}
                      {answered.length
                        ? answered.map((r) => `${r.requirement} (${RESULTS[r.result]})`).join("; ")
                        : item.id == null
                          ? "not linked to a Requirement"
                          : "no single Requirement"}
                    </div>
                  </div>
                );
              })}
            </>
          )}
        </div>
      ) : (
        <div role="tabpanel" id="panel-coverage" aria-labelledby="tab-coverage" className="small">
          {pack.coverage && (
            <p>
              <b>Keyword coverage: {pack.coverage.score}%</b> of the posting's Requirements, from your Requirement
              Results. It's for your information only: the Pack never adds a keyword your Evidence doesn't support.
            </p>
          )}
          {!linked && (
            <p role="note" className="banner banner-info">
              This Pack was written before Claims were linked to Requirements. Write a new Pack to see where each one
              is used.
            </p>
          )}
          {requirements.map((r, position) => {
            const using = claims.filter((claim) => claim.evidence.some((item) => answers(r, item)));
            const counted = inResume.get(r.requirement);
            return (
              <div key={position} className="evidence-item">
                <b>{r.requirement}</b> <span className="muted">{REQUIREMENT_KINDS[r.kind]}</span>, {RESULTS[r.result]}
                {counted != null && (counted ? ", in your resume" : ", not in this resume")}
                <div>
                  {r.profile_field ? (
                    "Decided by your Profile."
                  ) : !linked ? null : using.length > 0 ? (
                    <>
                      Used in:
                      <ul className="used-in">
                        {using.map((claim, at) => (
                          <li key={at}>
                            <ClaimLink
                              onClick={() => {
                                select(claim);
                                setView("evidence");
                              }}
                            >
                              {claim.text}
                            </ClaimLink>
                          </li>
                        ))}
                      </ul>
                    </>
                  ) : r.result === "missing" || r.result === "unknown" ? (
                    <>
                      Not in this Pack: no Evidence answers it yet.{" "}
                      {onAddToProfile && (
                        <button className="btn btn-small" onClick={() => onAddToProfile(r.requirement)}>
                          Add to Profile
                        </button>
                      )}
                    </>
                  ) : (
                    "Not used in this Pack."
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

type RemovedClaimsProps = {
  removed: RemovedClaim[];
  submitted: boolean;
  onKeep: (claimId: string) => Promise<unknown>;
  onUnkeep: (claimId: string) => Promise<unknown>;
  onCheck: (claimId: string) => Promise<unknown>;
  onAddToProfile?: (draft: string) => void;
};

// Claims Verification took out, behind a banner that opens them: add Evidence and check again, or
// keep one anyway after a warning, one Claim at a time.
function RemovedClaims({ removed, submitted, onKeep, onUnkeep, onCheck, onAddToProfile }: RemovedClaimsProps) {
  const [open, setOpen] = useState(false);
  // Draft IDs, so a list that changes meanwhile never confirms or checks a different Claim.
  const [confirming, setConfirming] = useState<string | null>(null);
  const [checking, setChecking] = useState<string | null>(null);
  const count = `${removed.length} ${removed.length === 1 ? "Claim" : "Claims"}`;
  const kept = removed.filter((claim) => claim.kept).length;
  return (
    <section className="banner banner-warning removed-claims" aria-label="Claims without Evidence">
      <div className="banner-row">
        <span className="banner-icon" aria-hidden="true">
          ⚠
        </span>
        <div className="banner-text">
          <b>{count} without Evidence</b>
          <div className="small">
            {kept > 0 && `${kept} kept by you. `}Verification held these back from your files. Add Evidence and check
            again, or keep one you know is true.
          </div>
        </div>
        <button className="btn" aria-expanded={open} onClick={() => setOpen(!open)}>
          {open ? "Hide" : "Review"} {count}
        </button>
      </div>
      {open && (
        <div className="removed-list">
          {removed.map((claim, index) => (
            <div key={claim.id ?? index} className="removed-item">
              {claim.kept ? (
                <Kept text={claim.text} />
              ) : (
                <>
                  <s>{claim.text}</s> <span className="pill pill-amber">{KINDS[claim.kind]}</span>
                </>
              )}
              <div className="small muted">{claim.reason}</div>
              {!claim.kept && <div className="small muted">{claim.next_step}</div>}
              {!submitted && (
                <div className="row">
                  {claim.kept ? (
                    <button className="btn btn-small" onClick={() => onUnkeep(claim.id!)}>
                      Stop keeping
                    </button>
                  ) : confirming !== null && confirming === claim.id ? (
                    <div role="alertdialog" aria-label="Keep this Claim?" className="confirm-box">
                      <b>Keep this?</b> We found no Evidence for it in your resume or Profile. Keep it only if it's
                      true: it goes in your files without any Evidence behind it.
                      <div className="row">
                        <button
                          className="btn btn-danger btn-small"
                          onClick={() => {
                            setConfirming(null);
                            void onKeep(claim.id!);
                          }}
                        >
                          Keep it, it's true
                        </button>
                        <button className="btn btn-small" onClick={() => setConfirming(null)}>
                          Cancel
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      {onAddToProfile && (
                        <button className="btn btn-small" onClick={() => onAddToProfile(claim.text)}>
                          Add Evidence
                        </button>
                      )}
                      {claim.can_check && (
                        <button
                          className="btn btn-small"
                          disabled={checking !== null}
                          onClick={() => {
                            setChecking(claim.id);
                            onCheck(claim.id!).finally(() => setChecking(null));
                          }}
                        >
                          {checking !== null && checking === claim.id ? "Checking…" : "Check again"}
                        </button>
                      )}
                      {claim.cant_keep === null ? (
                        <button className="btn btn-small" onClick={() => setConfirming(claim.id)}>
                          Keep anyway
                        </button>
                      ) : (
                        <span className="small">{claim.cant_keep}</span>
                      )}
                    </>
                  )}
                </div>
              )}
            </div>
          ))}
        </div>
      )}
    </section>
  );
}

// Shown wherever a version can be undone: ready, still being written, or waiting.
function BackButton({ pack, onPrevious }: { pack: Pack; onPrevious: () => void }) {
  return pack.has_previous ? (
    <button className="btn" onClick={onPrevious}>
      Back to previous version
    </button>
  ) : null;
}

// Below the documents, so it never covers them: ask for a new version, or go back one.
function ChangeRequestBox({
  pack,
  onRequest,
  onPrevious,
}: {
  pack: Pack;
  onRequest: (request: string) => Promise<boolean>;
  onPrevious: () => void;
}) {
  const [request, setRequest] = useState("");
  const [sending, setSending] = useState(false);
  const estimate = pack.estimate_usd ? ` (about ${dollars(pack.estimate_usd)})` : "";
  return (
    <section className="card">
      <h2>Request changes</h2>
      <label htmlFor="change-request" className="field-label">
        What should change?
      </label>
      <textarea
        id="change-request"
        className="input"
        rows={2}
        maxLength={pack.change_request_limit}
        placeholder="Lead with my evaluation work and shorten the cover letter."
        value={request}
        onChange={(event) => setRequest(event.target.value)}
      />
      <div className="row">
        <button
          className="btn btn-primary"
          disabled={sending || !request.trim()}
          onClick={() => {
            setSending(true);
            // The box keeps the request until the new version has started.
            onRequest(request.trim())
              .then((started) => started && setRequest(""))
              .finally(() => setSending(false));
          }}
        >
          {sending ? "Regenerating…" : `Regenerate${estimate}`}
        </button>
        <BackButton pack={pack} onPrevious={onPrevious} />
      </div>
      <p className="muted small">
        Version {pack.version}. Tone, order, emphasis and length change directly. New facts go through Verification
        and never count as Evidence.
      </p>
      {pack.change_requests.map((asked, position) => (
        <div key={position} className="muted small">
          Asked: {asked}
        </div>
      ))}
    </section>
  );
}

// The cover letter as plain text for pasting into a form: its paragraphs, signed with the name.
export function letterText(letter: NonNullable<Pack["cover_letter"]>, name: string | null): string {
  const paragraphs = letter.paragraphs.map((paragraph) => paragraph.map((sentence) => sentence.text).join(" "));
  return [...paragraphs, ...(name ? [name] : [])].join("\n\n");
}

const LOCKED = "Tick “I've reviewed this Application Pack” to unlock";

// One document's downloads as one button split in two, PDF and DOCX, each named in full for screen readers.
function Downloads({
  label,
  file,
  pair,
  reviewed,
  onDownload,
}: {
  label: "Resume" | "Cover letter";
  file: "resume" | "cover-letter";
  pair: Pair;
  reviewed: boolean;
  onDownload: (path: string) => void;
}) {
  const suffix = pair === "styled" ? "" : " (plain)";
  return (
    <div role="group" aria-label={`${label} downloads`} className="split" title={reviewed ? undefined : LOCKED}>
      <span className="split-label" aria-hidden="true">
        ↓ {label}
      </span>
      {(["pdf", "docx"] as const).map((format) => (
        <button
          key={format}
          className="split-half"
          aria-label={`${label} ${format.toUpperCase()}${suffix}`}
          disabled={!reviewed}
          onClick={() => onDownload(`${file}.${format}?pair=${pair}`)}
        >
          {format.toUpperCase()}
        </button>
      ))}
    </div>
  );
}

type FinishProps = {
  application: ApplicationData;
  onReview: (reviewed: boolean) => void;
  onSubmitted: () => void;
  onOutcome: (outcome: Outcome) => void;
  // The Check-in email offer, under the Submitted line once it's just been marked.
  offer?: ReactNode;
  deletes: ReactNode;
};

// The review card: the review tick, applying on the employer's site, the Outcome, and the deletes.
function Finish({ application, onReview, onSubmitted, onOutcome, offer, deletes }: FinishProps) {
  const { reviewed, submitted_at } = application;
  return (
    <section className="card" aria-label="Review and submit">
      {!application.name && (
        <p className="banner banner-warning small">
          Add your name to your Profile so it appears in your files and their names.
        </p>
      )}
      <label className="check">
        <input
          type="checkbox"
          checked={reviewed}
          disabled={!!submitted_at}
          onChange={(event) => onReview(event.target.checked)}
        />
        I've reviewed this Application Pack
      </label>
      <div className="row">
        {application.apply_url &&
          (reviewed ? (
            <a className="btn" href={application.apply_url} target="_blank" rel="noreferrer noopener">
              Open employer's application page
            </a>
          ) : (
            <button className="btn" disabled title={LOCKED}>
              Open employer's application page
            </button>
          ))}
        <button className="btn" disabled={!reviewed || !!submitted_at} onClick={onSubmitted}>
          {submitted_at ? `✓ Submitted ${new Date(submitted_at).toLocaleString()}` : "I submitted it on their site"}
        </button>
      </div>
      {offer}
      {submitted_at && <OutcomeButtons outcome={application.outcome} onOutcome={onOutcome} />}
      <p className="muted small">
        Job Copilot never submits for you. This Application has cost {dollars(application.cost_usd)} so far.
      </p>
      {deletes}
    </section>
  );
}

function OutcomeButtons({ outcome, onOutcome }: { outcome: Outcome | null; onOutcome: (outcome: Outcome) => void }) {
  return (
    <div className="outcome">
      <p className="card-label">Report Outcome</p>
      <div role="group" aria-label="Outcome" className="tabs">
        {(Object.keys(OUTCOMES) as Outcome[]).map((choice) => (
          <button key={choice} className="tab" aria-pressed={outcome === choice} onClick={() => onOutcome(choice)}>
            {OUTCOMES[choice]}
          </button>
        ))}
      </div>
    </div>
  );
}

// Applying with the person's own resume when there's no ready Application Pack.
function OwnResume({ applyUrl, onSubmitted }: { applyUrl: string | null; onSubmitted: () => void }) {
  return (
    <>
      {applyUrl && (
        <a className="btn" href={applyUrl} target="_blank" rel="noreferrer noopener">
          Open employer's application page
        </a>
      )}
      <button className="btn" onClick={onSubmitted}>
        I submitted it on their site
      </button>
    </>
  );
}

export function Application({
  id,
  onBack,
  onOpenSettings,
  onAddToProfile,
}: {
  id: string;
  onBack: () => void;
  onOpenSettings?: () => void;
  onAddToProfile?: (draft: string) => void;
}) {
  const [application, setApplication] = useState<ApplicationData | null>(null);
  const [picked, setPicked] = useState<Claim | null>(null);
  const [error, setError] = useState("");
  const [downloadError, setDownloadError] = useState("");
  const [pair, setPair] = useState<Pair>("styled");
  // What was copied, so "copied" shows only while that's still the letter shown and reviewed.
  const [copied, setCopied] = useState<{ text: string; failed: boolean } | null>(null);

  useEffect(() => {
    loadApplication(id).then((result) => (result.ok ? setApplication(result.data) : setError(result.message)));
  }, [id]);

  const generating = application?.pack?.status === "generating";
  usePolling(generating, async () => {
    const result = await loadApplication(id);
    if (result.ok) setApplication(result.data);
  });

  // Whether it worked, so a form can keep what was typed when it didn't.
  async function update(
    path: string,
    method: Method,
    failure: string,
    body?: unknown,
  ): Promise<boolean> {
    setError("");
    const result = await send<ApplicationData>(method, `/api/applications/${id}/${path}`, body, failure);
    if (!result.ok) {
      setError(result.message);
      return false;
    }
    setApplication(result.data);
    return true;
  }

  const retry = () => update("retry", "POST", "We couldn't retry. Try again in a moment.");
  const review = (reviewed: boolean) =>
    update("review", "PUT", "We couldn't save your review. Try again.", { reviewed });
  const [justSubmitted, setJustSubmitted] = useState(false);
  const offer = justSubmitted && <CheckInEmailOffer onSetUp={onOpenSettings} />;
  const submitted = async () => {
    if (await update("submitted", "POST", "We couldn't mark it as Submitted. Try again.")) setJustSubmitted(true);
  };
  const report = (outcome: Outcome) =>
    update("outcome", "PUT", "We couldn't save the Outcome. Try again.", { outcome });
  const deletePack = () => update("pack", "DELETE", "We couldn't delete the Pack. Try again.");
  const writePack = () => update("pack", "POST", "We couldn't start a new Pack. Try again.");
  const previous = () => update("previous", "POST", "We couldn't go back to the previous version. Try again.");
  const requestChanges = (request: string) =>
    update("changes", "POST", "We couldn't start the new version. Your request is still in the box, so try again.", {
      request,
    });

  // A file the ATS check refuses shows why instead of saving an error page.
  async function downloadFile(path: string) {
    setDownloadError("");
    const result = await download(`/api/applications/${id}/${path}`, "We couldn't download the file. Try again.");
    if (!result.ok) setDownloadError(result.message);
  }

  async function deleteApplication() {
    const result = await send("DELETE", `/api/applications/${id}`, undefined, "We couldn't delete this Application. Try again.");
    if (!result.ok) {
      setError(result.message);
      return;
    }
    onBack();
  }

  const pack = application?.pack;
  const ready = pack?.status === "ready";
  const reviewed = !!application?.reviewed;
  // The first Claim with Evidence is open until the person picks another one still in the Pack.
  const claims = ready ? allClaims(pack) : [];
  const selected = picked && claims.includes(picked) ? picked : (claims[0] ?? null);

  const letter = ready ? letterText(pack.cover_letter!, application!.name) : "";
  // Copying is another way of sending the letter out, so it waits for the review like downloads.
  async function copyLetter() {
    if (!letter) return;
    try {
      await navigator.clipboard.writeText(letter);
      setCopied({ text: letter, failed: false });
    } catch {
      setCopied({ text: letter, failed: true });
    }
  }
  const copyStatus =
    copied && reviewed && copied.text === letter
      ? copied.failed
        ? "We couldn't copy it. Select the letter's text in the preview and copy it instead."
        : "Cover letter copied."
      : "";

  const back = (
    <button className="btn btn-ghost" onClick={onBack}>
      <span aria-hidden="true">←</span> Back to Job Postings
    </button>
  );
  const deletes = application && (
    <div className="danger-row">
      {pack && pack.status !== "generating" && !application.submitted_at && (
        <ConfirmDelete
          label="Delete this Pack"
          question="Delete this Application Pack? The Application stays."
          onConfirm={deletePack}
        />
      )}
      <ConfirmDelete
        label="Delete this Application"
        question="Delete this Application and its Pack? The Job Posting stays."
        onConfirm={deleteApplication}
      />
    </div>
  );
  return (
    <section>
      <header className="page-header pack-header">
        <div>
          {back}
          {application && (
            <>
              <p className="eyebrow">
                Application Pack{pack?.model && ` · Written by ${pack.model}`} · {dollars(application.cost_usd)}
              </p>
              <h1>
                {application.title}
                {application.employer && `, ${application.employer}`}
              </h1>
            </>
          )}
        </div>
        {ready && (
          <div className="page-actions">
            <div
              role="group"
              aria-label="Which pair"
              className="tabs"
              title="Both read cleanly in an ATS. Use the plain pair for strict portals."
            >
              <button className="tab" aria-pressed={pair === "styled"} onClick={() => setPair("styled")}>
                Styled pair
              </button>
              <button className="tab" aria-pressed={pair === "plain"} onClick={() => setPair("plain")}>
                Plain pair
              </button>
            </div>
            <button className="btn" disabled={!reviewed} title={reviewed ? undefined : LOCKED} onClick={copyLetter}>
              Copy cover letter
            </button>
            <Downloads label="Resume" file="resume" pair={pair} reviewed={reviewed} onDownload={downloadFile} />
            <Downloads
              label="Cover letter"
              file="cover-letter"
              pair={pair}
              reviewed={reviewed}
              onDownload={downloadFile}
            />
          </div>
        )}
      </header>
      {ready && (
        <div className="pack-notices">
          {!reviewed && (
            <p className="small">
              Downloads, Copy cover letter and the application link unlock once you tick “I've reviewed this
              Application Pack” below.
            </p>
          )}
          <p className="small muted">Both pairs read cleanly in an ATS. Use the plain pair for strict portals.</p>
          {copyStatus && <p role="status">{copyStatus}</p>}
          {downloadError && (
            <p role="alert" className="banner banner-alert">
              {downloadError}
            </p>
          )}
        </div>
      )}
      {error && (
        <p role="alert" className="banner banner-alert">
          {error}
        </p>
      )}
      {application && !pack && application.submitted_at && (
        <section className="card state-card">
          <p>
            Submitted with your own resume on {new Date(application.submitted_at).toLocaleString()}, with no
            Application Pack.
          </p>
          {offer}
          <OutcomeButtons outcome={application.outcome} onOutcome={report} />
          {deletes}
        </section>
      )}
      {application && !pack && !application.submitted_at && (
        <section className="card state-card">
          <p>This Application has no Application Pack.</p>
          <div className="row">
            <button className="btn btn-primary" onClick={writePack}>
              Write a new Application Pack
            </button>
            <OwnResume applyUrl={application.apply_url} onSubmitted={submitted} />
          </div>
          {deletes}
        </section>
      )}
      {pack?.status === "generating" && (
        <section className="card state-card">
          <p>Writing and checking your Application Pack…</p>
          <BackButton pack={pack} onPrevious={previous} />
          {deletes}
        </section>
      )}
      {application && pack?.status === "waiting" && (
        <section className="card state-card">
          <div role="alert" className="banner banner-alert">
            <p>{pack.warning}</p>
            <div className="row">
              <button className="btn" onClick={retry}>
                Retry
              </button>
              <button className="btn" onClick={onOpenSettings}>
                Check model settings
              </button>
              <BackButton pack={pack} onPrevious={previous} />
              <OwnResume applyUrl={application.apply_url} onSubmitted={submitted} />
            </div>
          </div>
          {deletes}
        </section>
      )}
      {application && ready && (
        <>
          {pack.removed_claims!.length > 0 && (
            <RemovedClaims
              removed={pack.removed_claims!}
              submitted={!!application.submitted_at}
              onKeep={(claimId) =>
                update(`removed/${claimId}/keep`, "POST", "We couldn't keep this Claim. Try again.", {
                  confirmed: true,
                })
              }
              onUnkeep={(claimId) =>
                update(`removed/${claimId}/keep`, "DELETE", "We couldn't stop keeping this Claim. Try again.")
              }
              onCheck={(claimId) =>
                update(
                  `removed/${claimId}/check`,
                  "POST",
                  "We couldn't check this Claim again. Your Pack is unchanged, so try again later.",
                )
              }
              onAddToProfile={onAddToProfile}
            />
          )}
          {pack.extra_care && (
            <p role="note" className="banner banner-warning">
              Extra care: evals are failing. Check this Application Pack closely before you send it.
            </p>
          )}
          <ClaimPicker.Provider value={{ selected, select: setPicked }}>
            <div className="pack-row">
              <EvidencePanel pack={pack} onAddToProfile={onAddToProfile} />
              <section className="card preview-card">
                <div className="preview-head">
                  <span className="card-label">Tailored resume preview</span>
                  <span className="card-label ok">ATS-checked on every download</span>
                </div>
                <Resume resume={pack.resume!} signature={application} pair={pair} accent={application.accent_colour} />
              </section>
              <section className="card preview-card">
                <div className="preview-head">
                  <span className="card-label">Cover letter preview</span>
                  <span className="card-label ok">Click a Claim to inspect</span>
                </div>
                <CoverLetter
                  letter={pack.cover_letter!}
                  signature={application}
                  pair={pair}
                  accent={application.accent_colour}
                />
              </section>
            </div>
          </ClaimPicker.Provider>
        </>
      )}
      {application && (
        <div className="grid-2 pack-bottom">
          {ready && (
            <div className="stack">
              {!application.submitted_at && (
                <ChangeRequestBox pack={pack} onRequest={requestChanges} onPrevious={previous} />
              )}
              <Finish
                application={application}
                onReview={review}
                onSubmitted={submitted}
                onOutcome={report}
                offer={offer}
                deletes={deletes}
              />
            </div>
          )}
          <FormAnswers applicationId={application.id} />
        </div>
      )}
      {/* A long Pack page ends where it started, so there's no scrolling back up. */}
      <p className="muted small pack-footer">
        {back} Your Application Pack stays saved.
      </p>
    </section>
  );
}
