import type { CSSProperties } from "react";

// A Match's Band, and its pill on Job Postings and the Funnel.
export type Band = "High" | "Medium" | "Low";
export const BAND_PILLS: Record<Band, string> = { High: "pill pill-green", Medium: "pill pill-amber", Low: "pill pill-red" };

// Shown on both the Application page and the Applications list.
export type Outcome = "interview" | "offer" | "rejected" | "no_response";

export const OUTCOMES: Record<Outcome, string> = {
  interview: "Interview",
  offer: "Offer",
  rejected: "Rejected",
  no_response: "No response",
};

export type Kind = "hard_blocker" | "must_have" | "nice_to_have";
export type Result = "met" | "partial" | "missing" | "unknown";

// A Requirement's kind and Result, as the Matches and the Application page show them.
export const KINDS: Record<Kind, string> = { hard_blocker: "Hard Blocker", must_have: "Must-have", nice_to_have: "Nice-to-have" };
export const RESULTS: Record<Result, string> = { met: "Met", partial: "Partial", missing: "Missing", unknown: "Unknown" };

export type AccentColour = "navy" | "teal" | "burgundy" | "gold";

// Each accent colour's text colour and the light band behind headings, as the files use them.
export const ACCENTS: Record<AccentColour, { text: string; band: string }> = {
  navy: { text: "#1F3A5F", band: "#EAF0F6" },
  teal: { text: "#0F5E5E", band: "#E5F1F1" },
  burgundy: { text: "#7A1F3D", band: "#F6EAEE" },
  gold: { text: "#7A5C10", band: "#F6F0E0" },
};

// A role heading's closing date range, which the styled resume sets at the right margin.
const DATES =
  /,?\s*((?:[A-Z][a-z]{2,8}\.?\s+)?(?:19|20)\d{2}\s*(?:-|–|—|to|until)\s*(?:(?:[A-Z][a-z]{2,8}\.?\s+)?(?:19|20)\d{2}|[Pp]resent|[Nn]ow|[Cc]urrent|[Tt]oday))\s*$/;

export function splitDates(heading: string): [string, string | null] {
  const match = DATES.exec(heading);
  if (!match || match.index === 0) return [heading, null];
  return [heading.slice(0, match.index).replace(/[ ,]+$/, ""), match[1]];
}

// Model calls cost fractions of a cent, so costs show four decimal places unless told fewer.
export function dollars(cost: string, places = 4): string {
  return `$${Number(cost).toFixed(places)}`;
}

// The photo, small and round, as the styled resume sets it beside the name.
export const PHOTO_STYLE: CSSProperties = {
  width: 56,
  height: 56,
  borderRadius: "50%",
  objectFit: "cover",
  verticalAlign: "middle",
};

const DAY_MS = 86_400_000;
// Automatic deletions are announced in their last week.
const NOTICE_DAYS = 7;

// "This Pack will be deleted in 7 days", then what to know or do, in the last week before an
// automatic deletion.
export function deletionNotice(
  deletesOn: string | null | undefined,
  what: string,
  then = "",
  today = new Date(),
): string | null {
  if (!deletesOn) return null;
  const days = Math.round((Date.parse(deletesOn) - Date.parse(today.toISOString().slice(0, 10))) / DAY_MS);
  if (days > NOTICE_DAYS) return null;
  const when = days <= 0 ? "today" : `in ${days} ${days === 1 ? "day" : "days"}`;
  return `${what} will be deleted ${when}${then}`;
}
