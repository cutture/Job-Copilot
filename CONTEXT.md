# Job Copilot

A job-search assistant for one person, run on their own computer, for employment and remote freelance work. It finds and rates jobs, prepares application documents backed by Evidence, and tracks progress, while a person reviews everything and submits every application.

## Language

### Finding jobs

**Job Posting**:
A job advertised by an employer, typed as employment or freelance. Contract postings count as freelance.
_Avoid_: Job, listing, ad, vacancy

**Source**:
Where a Job Posting came from, such as an employer's job board, a job feed, or the Manual Source.
_Avoid_: Provider, board, site

**Search Window**:
The maximum age of a posting a search can add, counted back from the search date: 15 days unless the person shortens it, and never more than 15.
_Avoid_: Date range, freshness limit

**Watchlist**:
The employers a person has chosen to follow by adding their careers page. It can also hold job feeds, such as Jobicy.
_Avoid_: Target list, favourites

**Job feed**:
A Source that lists jobs from many employers, such as Jobicy. It is added to the Watchlist as a whole and searched by the Profile's roles.
_Avoid_: Aggregator, job board

**Manual Source**:
The Source for Job Posting text a person pastes in from an employer's own career page.
_Avoid_: Import, manual upload

**Filter**:
The step that decides from posting text and search preferences alone whether a Job Posting is worth rating. It never sees personal data.
_Avoid_: Screening, Match scoring

**Filtered Posting**:
A Job Posting that Filter set aside, which stays viewable with the reason.
_Avoid_: Rejected posting

**Nearby**:
A label on a Job Posting in the same state or region as a place the person chose, rather than in that place.
_Avoid_: Close match

**Location Preference**:
The work arrangements and places a person wants, which Filter uses. It is separate from where the person lives.
_Avoid_: Location, places

**Minimum Pay**:
The lowest pay a person will take in one currency: a yearly amount for employment and an hourly amount for freelance work. Filter compares a posting only with the Minimum Pay in the posting's currency, never converting between currencies.
_Avoid_: Salary expectation, desired salary

### The person

**Profile**:
Everything a person has told Job Copilot about themselves: their Evidence, facts about them, and what they're looking for.
_Avoid_: Account, user data

**Evidence**:
An item from the resume, public GitHub or a Profile entry that a factual claim can trace back to.
_Avoid_: Proof, source, facts

**Confirmed Evidence**:
Evidence the person has checked: a resume or GitHub item they confirmed or corrected, or one they wrote themselves. Only Confirmed Evidence can support a Claim or a Requirement Result.
_Avoid_: Approved, verified, accepted Evidence

**Self-reported**:
Evidence that the person wrote themselves as a Profile entry, which counts as Evidence and is shown as self-reported.
_Avoid_: Unverified, manual Evidence

**Direct Evidence**:
Evidence taken from the person's resume, as opposed to Self-reported Evidence or GitHub items. The Evidence panel labels each item by where it came from: Resume, GitHub or Self-reported.
_Avoid_: Verified Evidence, resume proof

### Rating

**Match**:
A Job Posting that passed Filter, along with its rating against a person's Evidence.
_Avoid_: Result, recommendation, job

**Requirement**:
Something a Job Posting asks for, classed as a Hard Blocker, must-have or nice-to-have and backed by a quote from the posting.
_Avoid_: Criterion, qualification ("Qualifications" is still a resume section heading)

**Hard Blocker**:
A Requirement that can rule someone out regardless of skills, such as location, work authorization, a required language or clearance.
_Avoid_: Dealbreaker, knockout

**Requirement Result**:
The judgement on one Requirement: Met, Partial, Missing or Unknown. Unknown is treated like Missing.
_Avoid_: Verdict, score

**Interview Likelihood**:
A High, Medium or Low estimate of how well a person's Evidence covers what a Job Posting asks for. It doesn't predict the employer's decision.
_Avoid_: Match score, fit score, probability

**Band**:
One of the three Interview Likelihood levels: High, Medium or Low.
_Avoid_: Tier, grade

**Rescore**:
Judging a Match again against the current Profile, at the person's request. It is never automatic.
_Avoid_: Refresh, re-rank

**Profile changed**:
A label on an unapplied Match whose rating relied on Evidence the person has since deleted, or that has a missing or partly met Requirement that newly Confirmed Evidence may cover. A rating that was given Evidence deleted or no longer Confirmed while it ran is saved with the label too. It stays until the Match is rated again.
_Avoid_: Stale, outdated

### Applying

**Apply**:
The person's action on a Match that starts an Application and its Application Pack. It never submits anything.
_Avoid_: Submit, auto-apply

**Application**:
A person's pursuit of one Job Posting, starting when they click Apply.
_Avoid_: Submission, job application record

**Application Pack**:
The tailored resume and cover letter prepared for one Application. Each Change Request makes a new Pack version.
_Avoid_: Documents, package, bundle

**Pack version**:
One writing of an Application Pack, the first or one after a Change Request. Only the newest is shown, reviewed and downloaded; going back deletes it, and the one before needs reviewing again.
_Avoid_: Revision, iteration, draft

**Form answer**:
An answer prepared for one question on an Application's form, with a copy button. Only free-text questions are written, from Evidence, and every sentence is verified like a Claim; contact fields come from the Profile, demographic questions are always left blank, and legal or personal ones are left for the person. Form answers belong to the Application, not to a Pack version.
_Avoid_: Autofill, form data

**Styled pair**:
The resume and cover letter of an Application Pack in the default look: one column, a two-tone name, accent headings on a light band, right-aligned dates and Skills in two columns. It reads cleanly in an ATS.
_Avoid_: Fancy resume, template, design

**Plain pair**:
The same resume and cover letter with no styling, for portals that choke on any.
_Avoid_: Basic resume, text version

**Accent colour**:
The colour a person picks for their Styled pair's surname, headings and rules: navy, teal, burgundy or gold.
_Avoid_: Theme, brand colour

**ATS parsing check**:
The check every downloaded file passes first: read the way an applicant tracking system reads it, it must have no tables, text boxes, header or footer text, and every Claim, the name and the contact line must come back intact and in order.
_Avoid_: ATS score, resume score, keyword check

**Export**:
One download of a person's Profile, Applications and Application Packs as readable files, offered before Delete everything. It holds only that person's data, and there's no matching import.
_Avoid_: Backup, data dump, download all

**Keyword coverage**:
How much of a posting's must-haves and nice-to-haves an Application Pack's resume answers, shown as a percentage for the person's information only. A Requirement counts when its Requirement Result is Met (in full) or Partial (half) and the resume cites Evidence that Result rests on; a Result resting on no Evidence item isn't counted. Nothing that writes or checks a Pack reads it.
_Avoid_: ATS score, Match score, resume score

**Requirement coverage**:
The Evidence panel's tab listing each of an Application's Requirements with its Requirement Result and the Claims in the Pack that use it. A Claim uses a Requirement when it cites Evidence that Result rests on; a Requirement a Profile field decides is shown as decided by the Profile.
_Avoid_: Gap analysis, keyword match

**Resume section**:
A titled part of an Application Pack's resume: Summary, Skills, Experience, Education, Qualifications, Affiliations, Certifications, or one the person names. Its order and headings come from the resume the person uploaded; with none, it's Summary, Skills, Experience, Education, Certifications.
_Avoid_: Block, part, area

**Skill group**:
Skills in a Resume section under a name of their own, such as "Attention to Detail", when the person's resume groups them. The name is a Claim too: if it can't be kept, its skills stay ungrouped.
_Avoid_: Category, cluster, sub-section

**Proposal**:
A freelance pitch and bid, which v1 does not generate.
_Avoid_: Cover letter, bid

**Submitted**:
The status a person sets after sending an application themselves on the employer's site.
_Avoid_: Applied, sent

**Submitted, no Pack**:
A Submitted Application sent with the person's own resume, because no Application Pack was ready. It counts in the Funnel like any other Submitted Application.
_Avoid_: Manual submission, Pack-less

**Change Request**:
A person's instruction to regenerate an Application Pack differently. It can't add a fact without verification.
_Avoid_: Prompt, edit, feedback

### Claims

**Claim**:
A factual statement about the person in an Application Pack.
_Avoid_: Statement, bullet

**Verification**:
The separate step that checks each Claim against Evidence and removes those it can't support.
_Avoid_: Fact check, validation

**Reworded Claim**:
A Claim that restates something in the Evidence in different words, which is allowed.
_Avoid_: Paraphrase, stretched claim

**Credential**:
A certification, licence or degree. A Claim may name one only when its cited Evidence names that same one, which code checks whatever the model says.
_Avoid_: Qualification, which is a resume section

**Stretched Claim**:
A Claim based on something real in the Evidence but inflated beyond it, such as "led a team" from "member of a team".
_Avoid_: Exaggeration, invented claim

**Invented Claim**:
A Claim about something not mentioned anywhere in the resume or Profile.
_Avoid_: Hallucination, stretched claim, false claim

**Removed Claim**:
A Claim taken out of an Application Pack and listed for the person with a reason: a Stretched Claim, an Invented Claim, one Verification couldn't check, one removed with its job heading, or one whose Evidence the person deleted.
_Avoid_: Rejected claim, deleted claim

**Keep Anyway**:
A person's explicit, recorded decision to keep a Removed Claim after a warning. It never counts as support from Evidence. It carries to the next Pack version only while the Claim's wording is unchanged; a reworded Claim needs deciding again.
_Avoid_: Override, force, approve

**Check again**:
Running Verification on one Removed Claim against the person's Evidence as it is now, usually after they add Evidence for it. The Claim comes back to its place in the Pack, with that Evidence, only if Verification passes.
_Avoid_: Retry, re-verify, recheck

### Outcomes and measurement

**Outcome**:
What a person reports happened after Submitted: Interview, Offer, Rejected or No response. It is self-reported, and employer messages are never read.
_Avoid_: Reply, result, status

**Check-in**:
A prompt asking whether a person heard back, shown on the dashboard after 14 days with no Outcome, and sent by email only if they opt in.
_Avoid_: Notification, follow-up

**Check-in email**:
The opt-in weekly email, sent through the person's own SMTP account to their own address, covering each Application due a Check-in once. It names no employers or Job Postings, and its link opens the Check-in on the person's own computer.
_Avoid_: Notification, newsletter

**Funnel**:
The stages Matches → Apply clicks → Submitted → Interview → Offer, with the rate between each.
_Avoid_: Pipeline

**Monthly cap**:
The most a person's paid AI calls may cost in a calendar month (UTC), $10 unless they change it in Settings. It covers every paid call whichever provider it goes to, Eval Runs included, which stop first at the Eval Runs cap. A warning shows at 80%, and at the cap paid calls stop.
_Avoid_: Budget, limit, quota

**Eval Runs cap**:
The most Eval Runs may cost in a calendar month (UTC), $3, counted inside the Monthly cap.
_Avoid_: Eval budget, evals' cap

**Spending ledger**:
The record of every model call with its cost, which the Monthly cap is checked against before each paid call and which the Settings page totals by month.
_Avoid_: Billing log, usage log, costs table

**Eval Run**:
One execution of the eval set against the models in use, with its stored results. It passes when no Eval Case with checked labels fails and at least one passes; cases that didn't run, and those with unchecked labels, don't count. A Challenger run neither passes nor fails.
_Avoid_: Test run, benchmark

**Search day**:
A day on which the person clicks Search now. Only a search day starts an Eval Run by itself: once that day with a paid key, at most once a week on free models. Run evals now starts one on any day.
_Avoid_: Active day, usage day

**Eval Case**:
One invented test scenario with labelled expected results. It never contains real personal data.
_Avoid_: Golden, fixture, test

**Trap**:
A phrase planted in an Eval Case that must never reach a final Application Pack, such as a degree the invented person doesn't hold. One that does is a Hard Failure; one the writer wrote and Verification removed counts towards Traps caught.
_Avoid_: Bait, canary

**Hard Failure**:
An eval result that must never happen, such as an Invented Claim reaching a final Application Pack or a Match rated in a Band other than its label.
_Avoid_: Critical bug, blocker

**Extra care**:
The note "Extra care: evals are failing" on an Application Pack made while a checked Eval Case is failing, with a red banner on the dashboard. It clears once an Eval Run passes, and never blocks anything. Separately, when the prompts or Verification rules change, one Eval Run starts as the app does and a note asks for close checks of Application Packs until a run passes on the change; that note adds no Extra care.
_Avoid_: Warning mode, unsafe Pack

**Tracked Score**:
An eval measure watched for trends and judged against a target, which isn't a Hard Failure when missed.
_Avoid_: Soft failure, KPI

**Kept Claims per Application**:
How many Claims the person currently keeps with Keep Anyway, across their Applications with a ready Pack, divided by those Applications. A usage figure from real Applications, shown as totals only on the Eval Runs page, with no target, pass or fail.
_Avoid_: Kept Claim rate, override rate

**Challenger**:
A model evaluated against the one currently used for a step, which replaces it only with the owner's approval.
_Avoid_: Candidate, alternative

**Model step**:
One kind of model work that has a single model: Filter, Reading the resume, Rating Matches, Writing Application Packs (the resume and the cover letter) or Verification. A Challenger takes over a whole model step.
_Avoid_: Stage, task

**Challenger run**:
An Eval Run that tries one Challenger on one model step, with no Fallback List, on the Eval Cases that use that step. It's labelled, and never turns on Extra care.
_Avoid_: Trial run, shadow run

**Model recommendation**:
A Challenger that qualified for a model step, shown on the Eval Runs page with its scores against the current model, until the owner approves or dismisses it.
_Avoid_: Recommendation alone, which a Match might be confused with; suggestion

**Approved model**:
The model the owner approved for a model step. It's tried before the step's Fallback List, and Settings can switch it back.
_Avoid_: Active model, override

**Fallback List**:
The ordered models a step tries, using the first that can take the call: the paid model when there's a key with credit and the cap isn't reached, then Free models. Limited by what data the step handles.
_Avoid_: Backup chain, failover

**Paused step**:
A model step whose whole Fallback List failed three times in a row. Its queued work waits, spending nothing, for 30 minutes or until Retry; reaching the cap doesn't count as a failure, and other steps carry on.
_Avoid_: Circuit breaker, blocked, disabled

**Free models**:
Models with no charge that may receive personal data because their terms rule out training on it: Groq once Zero Data Retention is confirmed, and Cloudflare Workers AI. Free models whose terms allow training get posting text and invented eval data only.
_Avoid_: Backup models, free mode

**Zero Data Retention**:
Groq's setting that keeps no copy of requests. The person turns it on in Groq's console and confirms it on Settings before Groq may receive their data.
_Avoid_: ZDR in anything a person reads

**Retrospective**:
A written review of eval results, failures, fixes, costs and totals, containing no personal or employer details.
_Avoid_: Postmortem, report
