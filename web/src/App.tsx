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
import type { View } from "./Frame";

// The screens whose header carries actions of their own, so the frame leaves it to them.
const OWN_HEADERS: View[] = ["postings", "applications", "profile", "evals"];

export function App() {
  const [view, setView] = useState<View>("postings");
  const [profileName, setProfileName] = useState<string | null>(null);
  const [evidenceDraft, setEvidenceDraft] = useState("");
  const [applicationId, setApplicationId] = useState<string | null>(null);

  // The avatar's initials; read again on each page change, so a name saved on the Profile shows.
  useEffect(() => {
    load<{ name?: unknown }>("/api/profile", "We couldn't load your Profile.").then((result) => {
      if (result.ok) setProfileName(typeof result.data?.name === "string" ? result.data.name : null);
    });
  }, [view, applicationId]);

  function navigate(next: View) {
    setApplicationId(null);
    if (next === "profile") setEvidenceDraft("");
    setView(next);
  }

  function addToProfile(draft: string) {
    setApplicationId(null);
    setEvidenceDraft(draft);
    setView("profile");
  }

  if (applicationId) {
    return (
      <Frame view={view} name={profileName} onNavigate={navigate} header={false}>
        <Application
          id={applicationId}
          onBack={() => navigate("postings")}
          onOpenSettings={() => {
            setApplicationId(null);
            setView("spending");
          }}
          onAddToProfile={addToProfile}
        />
      </Frame>
    );
  }

  return (
    // Job Postings, Applications, Profile and Eval Runs draw their own headers, for the actions only they hold.
    <Frame view={view} name={profileName} onNavigate={navigate} header={!OWN_HEADERS.includes(view)}>
      {view === "postings" && <JobPostings onOpen={setApplicationId} onAddToProfile={addToProfile} />}
      {view === "applications" && <Applications onOpen={setApplicationId} onBrowse={() => navigate("postings")} />}
      {view === "funnel" && <Funnel />}
      {view === "profile" && <Profile key={evidenceDraft} draft={evidenceDraft} />}
      {view === "evals" && <EvalRuns />}
      {view === "spending" && (
        <div className="settings-grid">
          <Spending />
          <ModelSettings>
            <StepModels />
          </ModelSettings>
          <CheckInEmailSettings />
        </div>
      )}
    </Frame>
  );
}
