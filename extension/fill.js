// Fills a hosted Greenhouse form from a fill plan, only when the person clicks Fill this form.
//
// It only ever sets the value of plain text fields and fires the input and change events a
// person's typing would. It never clicks, never submits and never presses a key, and a test
// scans this folder for any way to do so. Values are used once and never stored.
"use strict";

(() => {
  // Text fields a person types into. Files, dropdowns, checkboxes and radios are theirs.
  const TEXT_TYPES = new Set(["", "text", "email", "tel", "url"]);
  // Captcha, emailed-code and one-time-code steps are never touched.
  const GUARDED = /captcha|security[_ -]?code|verification|one[_ -]?time|otp|passcode/i;
  // The words a contact field's label must have, beside its Greenhouse name.
  const CONTACT_LABELS = {
    first_name: "first name",
    last_name: "last name",
    email: "email",
  };

  function normalise(text) {
    return String(text || "")
      .replace(/\*/g, " ")
      .replace(/\s+/g, " ")
      .trim()
      .toLowerCase();
  }

  function labelOf(field) {
    const doc = field.ownerDocument;
    const labelled = field.getAttribute("aria-labelledby");
    if (labelled) {
      const text = labelled
        .split(/\s+/)
        .map((id) => doc.getElementById(id)?.textContent || "")
        .join(" ");
      if (text.trim()) return normalise(text);
    }
    if (field.labels && field.labels.length) return normalise(field.labels[0].textContent);
    return normalise(field.getAttribute("aria-label"));
  }

  function guarded(field) {
    const marks = [field.name, field.id, field.getAttribute("autocomplete"), labelOf(field)].join(" ");
    return GUARDED.test(marks) || Boolean(field.closest("[class*='captcha' i], [id*='captcha' i]"));
  }

  function textFields(doc) {
    return [...doc.querySelectorAll("input, textarea")].filter(
      (field) =>
        (field.tagName === "TEXTAREA" || TEXT_TYPES.has((field.getAttribute("type") || "").toLowerCase())) &&
        !field.disabled &&
        !field.readOnly &&
        !guarded(field),
    );
  }

  // Sets the value through the element's own setter, so the page's framework sees the change.
  function setValue(field, value) {
    const proto = field.tagName === "TEXTAREA" ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    Object.getOwnPropertyDescriptor(proto, "value").set.call(field, value);
    field.dispatchEvent(new Event("input", { bubbles: true }));
    field.dispatchEvent(new Event("change", { bubbles: true }));
  }

  // The one field for this plan entry, or a reason it was left for the person.
  function locate(fields, entry) {
    const label = normalise(entry.label);
    let found;
    if (entry.name) {
      const words = CONTACT_LABELS[entry.name];
      found = fields.filter(
        (field) => (field.name === entry.name || field.id === entry.name) && words && labelOf(field).includes(words),
      );
    } else {
      found = fields.filter((field) => labelOf(field) === label);
    }
    if (found.length === 1) return { field: found[0] };
    return {
      reason: found.length ? "more than one matching field; fill it yourself" : "no matching field; fill it yourself",
    };
  }

  // plan: [{ label, name?, value }]. Fills what it can; returns the fields it set and what it
  // left, with why.
  function place(doc, plan) {
    const fields = textFields(doc);
    const placed = [];
    const left = [];
    for (const entry of plan) {
      const { field, reason } = locate(fields, entry);
      if (!field) {
        left.push({ label: entry.label, reason });
      } else if (field.value.trim()) {
        left.push({ label: entry.label, reason: "you'd already filled it" });
      } else {
        setValue(field, String(entry.value));
        placed.push({ field, label: entry.label, value: String(entry.value) });
      }
    }
    return { placed, left };
  }

  const pause = (ms) => new Promise((done) => setTimeout(done, ms));

  // ponytail: one fixed wait and one refill held on every live form tested; a slower form that
  // still clears it is reported, never left wrong.
  // Fills, then checks each field after a moment: a form that is still starting up may clear
  // values it didn't see typed. A cleared field is filled once more; one still cleared, or one
  // the form changed, is reported for the person to check.
  async function fill(doc, plan, wait = 1000) {
    const { placed, left } = place(doc, plan);
    await pause(wait);
    const cleared = placed.filter(({ field }) => !field.value.trim());
    for (const { field, value } of cleared) setValue(field, value);
    if (cleared.length) await pause(wait);
    const filled = [];
    for (const { field, label, value } of placed) {
      if (field.value === value) filled.push(label);
      else if (!field.value.trim()) left.push({ label, reason: "the form cleared it; type it yourself" });
      else left.push({ label, reason: "the form changed it; check it" });
    }
    return { filled, left };
  }

  // A hosted or embedded Greenhouse form's job ID, or null on any other page.
  function greenhouseJobId(location) {
    const url = new URL(location.href);
    if (!/^(job-boards|boards)\.greenhouse\.io$/.test(url.hostname)) return null;
    const id = url.pathname.match(/\/jobs\/(\d+)/)?.[1] || url.searchParams.get("token");
    return id && /^\d{1,20}$/.test(id) ? id : null;
  }

  globalThis.JobCopilotFill = { fill, greenhouseJobId };
})();
