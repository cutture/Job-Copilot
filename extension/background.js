// Fills the form in one tab when the person clicks Fill this form: asks the form's frame for
// its Greenhouse job ID, gets the fill plan from the local app, and hands it to that frame.
// Nothing is stored: the plan lives only for this one call.
"use strict";

// ponytail: the app's default port; a WEB_PORT other than 8765 needs this and the manifest's
// host permission changed, or an options page if that's ever common.
const APP = "http://127.0.0.1:8765";

async function ask(tabId, message) {
  try {
    return await chrome.tabs.sendMessage(tabId, message);
  } catch {
    return undefined;
  }
}

async function fillTab(tabId) {
  const job = await ask(tabId, { type: "job" });
  if (!job?.jobId) return { error: "This isn't a Greenhouse application form." };
  let response;
  try {
    response = await fetch(`${APP}/api/extension/greenhouse/${job.jobId}`, { credentials: "omit" });
  } catch {
    return { error: "Job Copilot isn't running. Start it, then try again." };
  }
  if (response.status === 404 || response.status === 409) {
    return { error: (await response.json()).detail };
  }
  if (!response.ok) return { error: "Job Copilot couldn't prepare this form. Try again." };
  const form = await response.json();
  const report = await ask(tabId, { type: "fill", jobId: job.jobId, plan: form.plan });
  if (!report) return { error: "The form changed before it could be filled. Try again." };
  return { title: form.title, filled: report.filled, left: [...report.left, ...form.left] };
}

chrome.runtime.onMessage.addListener((message, sender, reply) => {
  // Only the extension's own popup asks: never a content script, which runs in a page's tab.
  if (sender.id !== chrome.runtime.id || sender.tab || message?.type !== "fill-tab") return false;
  fillTab(message.tabId).then(reply);
  return true;
});
