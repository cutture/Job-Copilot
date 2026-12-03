// Runs in each Greenhouse form frame, in the extension's own isolated world: the page's
// scripts can't see the fill plan or this code. It answers two messages from the extension.
"use strict";

chrome.runtime.onMessage.addListener((message, _sender, reply) => {
  const jobId = globalThis.JobCopilotFill.greenhouseJobId(location);
  // Frames that aren't a Greenhouse form stay silent, so the form's frame answers.
  if (!jobId || !document.querySelector("form")) return false;
  if (message?.type === "job") reply({ jobId });
  // A plan fills only the job it was made for, even if the tab has moved on to another job.
  if (message?.type === "fill" && message.jobId === jobId && Array.isArray(message.plan)) {
    globalThis.JobCopilotFill.fill(document, message.plan).then(reply);
    return true;
  }
  return false;
});
