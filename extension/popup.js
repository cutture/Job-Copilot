"use strict";

const result = document.getElementById("result");

function list(heading, items) {
  if (!items.length) return;
  const title = document.createElement("p");
  title.textContent = heading;
  const ul = document.createElement("ul");
  for (const item of items) {
    const li = document.createElement("li");
    li.textContent = item;
    ul.append(li);
  }
  result.append(title, ul);
}

document.getElementById("fill").addEventListener("click", async () => {
  result.textContent = "Filling…";
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  const report = tab ? await chrome.runtime.sendMessage({ type: "fill-tab", tabId: tab.id }) : null;
  result.textContent = "";
  if (!report || report.error) {
    result.textContent = report?.error || "Open a Greenhouse application form first.";
    return;
  }
  list(`Filled for ${report.title}:`, report.filled);
  list(
    "Left for you:",
    report.left.map((item) => `${item.label} (${item.reason})`),
  );
  if (!report.filled.length) result.prepend("Nothing was filled.");
});
