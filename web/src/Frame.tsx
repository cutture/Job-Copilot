import type { ReactNode } from "react";
import { EvalBanner } from "./EvalRuns";
import { SpendingBanner } from "./Spending";

export type View = "postings" | "applications" | "funnel" | "profile" | "evals" | "spending";
// Where to go: a page, and on it an Application to open, an Evidence draft or a section to show.
export type Target = {
  view: View;
  application?: string;
  evidenceDraft?: string;
  section?: "check-in" | "check-in-email";
};
export type Go = (target: Target) => void;

// Hand-drawn 20 px line icons; each button names itself, so the drawings stay hidden from screen readers.
function Icon({ children }: { children: ReactNode }) {
  return (
    <svg
      aria-hidden="true"
      width="20"
      height="20"
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.8"
      strokeLinecap="round"
      strokeLinejoin="round"
    >
      {children}
    </svg>
  );
}

const PERSON = (
  <Icon>
    <circle cx="12" cy="8" r="4" />
    <path d="M4 21c0-4 4-6 8-6s8 2 8 6" />
  </Icon>
);

const PAGES: { view: View; label: string; eyebrow: string; icon: ReactNode }[] = [
  {
    view: "postings",
    label: "Job Postings",
    eyebrow: "Job Copilot · Discovery",
    icon: (
      <Icon>
        <rect x="3" y="7" width="18" height="13" rx="2" />
        <path d="M9 7V5a2 2 0 0 1 2-2h2a2 2 0 0 1 2 2v2M3 13h18" />
      </Icon>
    ),
  },
  {
    view: "applications",
    label: "Applications",
    eyebrow: "Job Copilot · Tracking",
    icon: (
      <Icon>
        <path d="M21 3 3 10.5l7 2.5 2.5 7L21 3Z" />
        <path d="m10 13 4.5-4.5" />
      </Icon>
    ),
  },
  {
    view: "funnel",
    label: "Funnel",
    eyebrow: "Job Copilot · Analytics",
    icon: (
      <Icon>
        <path d="M4 20h16M7 16v-5M12 16V6M17 16v-8" />
      </Icon>
    ),
  },
  { view: "profile", label: "Profile", eyebrow: "Job Copilot · Identity & Evidence", icon: PERSON },
  {
    view: "evals",
    label: "Eval Runs",
    eyebrow: "Job Copilot · Verification",
    icon: (
      <Icon>
        <path d="M9 3h6M10 3v6l-5.5 9.5A2 2 0 0 0 6.2 21h11.6a2 2 0 0 0 1.7-2.5L14 9V3" />
        <path d="M7.5 15h9" />
      </Icon>
    ),
  },
  {
    view: "spending",
    label: "Settings",
    eyebrow: "Job Copilot · Configuration",
    icon: (
      <Icon>
        <path d="M4 6h10M18 6h2M4 12h4M12 12h8M4 18h12M20 18h0" />
        <circle cx="16" cy="6" r="2" />
        <circle cx="10" cy="12" r="2" />
        <circle cx="18" cy="18" r="2" />
      </Icon>
    ),
  },
];

// The first letters of the first and last words of a name, for the avatar.
export function initials(name: string | null | undefined): string {
  const words = (name ?? "").trim().split(/\s+/).filter(Boolean);
  if (!words.length) return "";
  const first = Array.from(words[0])[0];
  const last = words.length > 1 ? Array.from(words[words.length - 1])[0] : "";
  return (first + last).toUpperCase();
}

// The icon bar: the app mark, a button per page, and the avatar that opens the Profile.
function Rail({ view, name, go }: { view: View; name: string | null; go: Go }) {
  const letters = initials(name);
  return (
    <aside className="rail">
      <div className="mark" aria-hidden="true">
        JC
      </div>
      <nav aria-label="Pages">
        {PAGES.map((page) => (
          <button
            key={page.view}
            className="rail-button"
            aria-label={page.label}
            data-tip={page.label}
            aria-pressed={view === page.view}
            onClick={() => go({ view: page.view })}
          >
            {page.icon}
          </button>
        ))}
      </nav>
      <button
        className="rail-button avatar"
        aria-label="Your Profile"
        data-tip="Your Profile"
        onClick={() => go({ view: "profile" })}
      >
        {letters || PERSON}
      </button>
    </aside>
  );
}

// Every screen's frame: the icon bar, the warnings strip, and the page header with the page's own
// actions, unless the screen has a header of its own.
// A screen's eyebrow and title, as the icon bar names it, with its actions on the right.
export function PageHeader({ view, actions }: { view: View; actions?: ReactNode }) {
  const page = PAGES.find((candidate) => candidate.view === view)!;
  return (
    <header className="page-header">
      <div>
        <p className="eyebrow">{page.eyebrow}</p>
        <h1>{page.label}</h1>
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

export function Frame({
  view,
  name,
  go,
  header = true,
  actions,
  children,
}: {
  view: View;
  name: string | null;
  go: Go;
  header?: boolean;
  actions?: ReactNode;
  children: ReactNode;
}) {
  return (
    <div className="shell">
      <Rail view={view} name={name} go={go} />
      <main className="content">
        <EvalBanner />
        <SpendingBanner />
        {header && <PageHeader view={view} actions={actions} />}
        {children}
      </main>
    </div>
  );
}
