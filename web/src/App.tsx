import { useEffect, useState } from "react";
import { load } from "./api";
import { Application } from "./Application";
import { Applications } from "./Applications";
import { EvalRuns } from "./EvalRuns";
import { Funnel } from "./Funnel";
import { JobPostings } from "./JobPostings";
import { Profile } from "./Profile";
import { ModelSettings } from "./ModelSettings";
import { CheckInEmailSettings } from "./CheckInEmail";
import { StepModels } from "./Recommendations";
import { Spending } from "./Spending";
import { Frame } from "./Frame";
import type { Target, View } from "./Frame";

// The screens whose header carries actions of their own, so the frame leaves it to them.
const OWN_HEADERS: View[] = ["postings", "applications", "profile", "evals"];

// A link from outside, such as a Check-in email's, still opens at its section.
function fromAddress(): Target {
  if (window.location.hash === "#check-in") return { view: "postings", section: "check-in" };
  if (window.location.hash === "#check-in-email") return { view: "spending", section: "check-in-email" };
  return { view: "postings" };
}

export function App() {
  // Each move replaces the whole target, so an Application, Evidence draft or section never outlives it.
  const [target, go] = useState<Target>(fromAddress);
  const { view, application, evidenceDraft = "", section } = target;
  const [profileName, setProfileName] = useState<string | null>(null);

  // The avatar's initials; read again on each page change, so a name saved on the Profile shows.
  useEffect(() => {
    load<{ name?: unknown }>("/api/profile", "We couldn't load your Profile.").then((result) => {
      if (result.ok) setProfileName(typeof result.data?.name === "string" ? result.data.name : null);
    });
  }, [view, application]);

  if (application) {
    return (
      <Frame view={view} name={profileName} go={go} header={false}>
        <Application id={application} go={go} />
      </Frame>
    );
  }

  return (
    // Job Postings, Applications, Profile and Eval Runs draw their own headers, for the actions only they hold.
    <Frame view={view} name={profileName} go={go} header={!OWN_HEADERS.includes(view)}>
      {view === "postings" && <JobPostings go={go} section={section} />}
      {view === "applications" && <Applications go={go} />}
      {view === "funnel" && <Funnel />}
      {view === "profile" && <Profile key={evidenceDraft} evidenceDraft={evidenceDraft} />}
      {view === "evals" && <EvalRuns />}
      {view === "spending" && (
        <div className="settings-grid">
          <Spending />
          <ModelSettings>
            <StepModels />
          </ModelSettings>
          <CheckInEmailSettings scrollTo={section === "check-in-email"} />
        </div>
      )}
    </Frame>
  );
}
