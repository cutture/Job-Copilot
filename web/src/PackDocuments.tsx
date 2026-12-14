import { createContext, useContext } from "react";
import type { CSSProperties } from "react";
import { ACCENTS, PHOTO_STYLE, splitDates } from "./labels";
import type { AccentColour, Kind, Result } from "./labels";

export type EvidenceRef = {
  text: string;
  origin: "resume" | "self_reported" | "github" | "profile";
  // Deleted after this Pack was Submitted; the Pack stays as it was sent.
  deleted?: boolean;
  // The Evidence item's ID; null for a Profile fact.
  id?: number | null;
};
// kept: kept with Keep Anyway, so it has no Evidence; labelled here, never in the files.
export type Claim = { text: string; evidence: EvidenceRef[]; kept?: boolean };
// One of the Application's Requirements and the Evidence its Result rests on.
export type Requirement = {
  requirement: string;
  kind: Kind;
  result: Result;
  evidence_ids: number[];
  // The Profile field that decides it, such as a Hard Blocker; no Claim answers those.
  profile_field?: string | null;
};
export type RemovedClaim = {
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
export type Pack = {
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
// What both files start with, and the letter is signed with: from the Profile.
export type Signature = { name: string | null; contact: string | null; has_photo: boolean };
export type Pair = "styled" | "plain";
type Props<T> = { signature: Signature; pair: Pair; accent: AccentColour } & T;

// A white page, as the files print: the styled pair in the files' sans-serif font, the plain pair in serif.
const pageClass = (pair: Pair) => `doc-page doc-${pair}`;

const sectionHeading: CSSProperties = { margin: "12px 0 2px", borderBottom: "1px solid #52606d", fontSize: 14 };
// The Claim open in the Evidence panel, and how a Claim in the documents opens it; private to
// the documents, which the screen tells which Claim is picked.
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
export function ClaimLink({ selected, onClick, children }: { selected?: boolean; onClick: () => void; children: string }) {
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
      className="claim-link"
    >
      {children}
    </span>
  );
}

// A kept Claim, labelled on screen only.
export function Kept({ text }: { text: string }) {
  return (
    <>
      {text}
      <span className="kept-badge">Kept by you</span>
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
export const KINDS = {
  stretched: "Stretched",
  invented: "No Evidence",
  unchecked: "Not checked",
  evidence_deleted: "Evidence deleted",
  with_heading: "Removed with its job heading",
};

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

// The resume and cover letter as the files print them, side by side, each Claim with Evidence
// opening it in the Evidence panel; drawn from the Pack alone, with nothing fetched.
export function PackDocuments({
  pack,
  signature,
  pair,
  accent,
  selected,
  onSelect,
}: Props<{ pack: Pack; selected: Claim | null; onSelect: (claim: Claim) => void }>) {
  return (
    <ClaimPicker.Provider value={{ selected, select: onSelect }}>
      <section className="card preview-card">
        <div className="preview-head">
          <span className="card-label">Tailored resume preview</span>
          <span className="card-label ok">ATS-checked on every download</span>
        </div>
        <Resume resume={pack.resume!} signature={signature} pair={pair} accent={accent} />
      </section>
      <section className="card preview-card">
        <div className="preview-head">
          <span className="card-label">Cover letter preview</span>
          <span className="card-label">Click a Claim to inspect</span>
        </div>
        <CoverLetter letter={pack.cover_letter!} signature={signature} pair={pair} accent={accent} />
      </section>
    </ClaimPicker.Provider>
  );
}
