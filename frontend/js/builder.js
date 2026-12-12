// "No resume? Build one here": a few questions that become a profile for matching, and a
// formatted resume (the Classic design) to download as PDF or Word, or keep in the account.
//
// Answers stay in this tab's memory. To make the resume file, they are sent to the JobConnect
// server, which makes the file and keeps nothing. Name, phone, email, and the summary are
// never part of the profile sent for matching.

import { api, ApiError, getSession } from "./api.js";
import { accounts, forgetMe, goTo, loadMe } from "./account.js";
import { alertBox, chipEditor, toast } from "./components.js";
import { el, replace } from "./dom.js";
import { MATCH_ROUTE } from "./routes.js";
import {
  answersToDraft,
  answersToProfile,
  checkAnswers,
  EDUCATION_LEVELS,
  emptyAnswers,
  emptyAward,
  emptyJob,
  emptyProject,
  LICENSE_SUGGESTIONS,
  LIMITS,
  SKILL_SUGGESTIONS,
  yearChoices,
} from "./resume-model.js";

export const BUILD_ROUTE = "#/build";
const PREVIEW_DELAY_MS = 900;

const answers = emptyAnswers();

window.addEventListener("jobconnect:session-cleared", () => {
  Object.assign(answers, emptyAnswers());
});

function textField(id, label, value, onInput, { hint, maxlength = LIMITS.text, type = "text",
  autocomplete = "off", required = false } = {}) {
  const input = el("input", { type, id, maxlength: String(maxlength), autocomplete, value });
  if (hint) input.setAttribute("aria-describedby", `${id}-hint`);
  input.addEventListener("input", () => onInput(input.value));
  return el("div", { class: "field" },
    el("label", { for: id }, label,
      required ? null : el("span", { class: "optional" }, " (optional)")),
    hint ? el("p", { class: "hint", id: `${id}-hint` }, hint) : null,
    input);
}

function selectField(id, label, choices, value, onChange) {
  const select = el("select", { id },
    choices.map(([optionValue, text]) => el("option", {
      value: optionValue, selected: String(optionValue) === String(value ?? ""),
    }, text)));
  select.addEventListener("change", () => onChange(select.value));
  return el("div", { class: "field" }, el("label", { for: id }, label), select);
}

function areaField(id, label, value, onInput, { hint, maxlength, rows = 3 }) {
  const area = el("textarea", { id, rows: String(rows), maxlength: String(maxlength) });
  if (hint) area.setAttribute("aria-describedby", `${id}-hint`);
  area.value = value;
  area.addEventListener("input", () => onInput(area.value));
  return el("div", { class: "field" },
    el("label", { for: id }, label, el("span", { class: "optional" }, " (optional)")),
    hint ? el("p", { class: "hint", id: `${id}-hint` }, hint) : null,
    area);
}

// -- the work history -------------------------------------------------------------------

function jobsEditor(onChange) {
  const list = el("ol", { class: "builder-jobs" });
  const addButton = el("button", { type: "button", class: "button button-secondary" },
    "Add another job");
  const years = yearChoices();
  const fromChoices = [["", "Year"], ...years.map((y) => [y, y])];
  const toChoices = [["", "Year"], ["present", "Present (still there)"], ...years.map((y) => [y, y])];

  function paint(focusIndex = null) {
    replace(list, answers.jobs.map((job, i) => el("li", { class: "builder-job" },
      el("div", { class: "builder-job-head" },
        el("h3", {}, `Job ${i + 1}`),
        answers.jobs.length > 1 ? el("button", {
          type: "button", class: "button-link",
          onclick: () => {
            answers.jobs.splice(i, 1);
            paint(Math.max(0, i - 1));
            onChange();
          },
        }, "Remove", el("span", { class: "visually-hidden" }, ` job ${i + 1}`)) : null),
      el("div", { class: "builder-grid" },
        textField(`job-${i}-title`, "Job title", job.title, (v) => { job.title = v; },
          { required: true }),
        textField(`job-${i}-company`, "Employer", job.company, (v) => { job.company = v; })),
      el("div", { class: "builder-grid builder-dates" },
        selectField(`job-${i}-start`, "From", fromChoices, job.start,
          (v) => { job.start = v; onChange(); }),
        selectField(`job-${i}-end`, "To", toChoices, job.end,
          (v) => { job.end = v; onChange(); })),
      areaField(`job-${i}-duties`, "What you did", job.duties, (v) => { job.duties = v; },
        { hint: "One thing per line, for example: Opened and closed the store",
          maxlength: LIMITS.duties }))));
    addButton.hidden = answers.jobs.length >= LIMITS.jobs;
    if (focusIndex !== null) {
      const target = document.getElementById(`job-${focusIndex}-title`);
      if (target) target.focus();
    }
  }

  addButton.addEventListener("click", () => {
    answers.jobs.push(emptyJob());
    paint(answers.jobs.length - 1);
  });
  paint();
  return el("div", {}, list, addButton);
}

// -- optional lists (projects, awards) ---------------------------------------------------

/**
 * A list that starts empty, with an Add button. Each item gets its fields from
 * fields(item, index); Remove takes it out again.
 */
function listEditor({ items, noun, emptyItem, fields, limit, onChange, idPrefix }) {
  const list = el("ol", { class: "builder-jobs" });
  const addButton = el("button", { type: "button", class: "button button-secondary" },
    `Add ${noun === "award" ? "an" : "a"} ${noun}`);

  function paint(focusIndex = null) {
    replace(list, items.map((item, i) => el("li", { class: "builder-job" },
      el("div", { class: "builder-job-head" },
        el("h3", {}, `${noun[0].toUpperCase()}${noun.slice(1)} ${i + 1}`),
        el("button", {
          type: "button", class: "button-link",
          onclick: () => {
            items.splice(i, 1);
            paint(items.length ? Math.max(0, i - 1) : "add");
            onChange();
          },
        }, "Remove", el("span", { class: "visually-hidden" }, ` ${noun} ${i + 1}`))),
      fields(item, i))));
    list.hidden = !items.length;
    addButton.hidden = items.length >= limit;
    if (focusIndex === "add") addButton.focus();
    else if (focusIndex !== null) document.getElementById(`${idPrefix}-${focusIndex}-name`)?.focus();
  }

  addButton.addEventListener("click", () => {
    items.push(emptyItem());
    paint(items.length - 1);
  });
  paint();
  return el("div", { class: "builder-list" }, list, addButton);
}

function projectFields(project, i, onChange) {
  const years = [["", "Year"], ...yearChoices().map((y) => [y, y])];
  return el("div", {},
    el("div", { class: "builder-grid" },
      textField(`project-${i}-name`, "Project name", project.name,
        (v) => { project.name = v; }, { required: true }),
      selectField(`project-${i}-year`, "Year", years, project.year,
        (v) => { project.year = v; onChange(); }),
      textField(`project-${i}-link`, "Link", project.link, (v) => { project.link = v; },
        { hint: "A website or portfolio address, if there is one" })),
    areaField(`project-${i}-details`, "What you did or made", project.details,
      (v) => { project.details = v; },
      { hint: "One thing per line, for example: Built shelving for the church food pantry",
        maxlength: LIMITS.duties }));
}

function awardFields(award, i, onChange) {
  const years = [["", "Year"], ...yearChoices().map((y) => [y, y])];
  return el("div", { class: "builder-grid" },
    textField(`award-${i}-name`, "Award name", award.name, (v) => { award.name = v; },
      { required: true }),
    textField(`award-${i}-giver`, "Given by", award.giver, (v) => { award.giver = v; },
      { hint: "For example, an employer, school, or club" }),
    selectField(`award-${i}-year`, "Year", years, award.year,
      (v) => { award.year = v; onChange(); }));
}

// -- files ------------------------------------------------------------------------------

async function saveFile(response, fallbackName) {
  const blob = await response.blob();
  const header = response.headers.get("Content-Disposition") || "";
  const match = header.match(/filename\*=UTF-8''([^;]+)/) || header.match(/filename="([^"]+)"/);
  const name = match ? decodeURIComponent(match[1]) : fallbackName;
  const url = URL.createObjectURL(blob);
  const link = el("a", { href: url, download: name });
  document.body.appendChild(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
  return name;
}

// -- the page ---------------------------------------------------------------------------

export function renderBuilder(main, { filterFields, filters, onResults, showDialog }) {
  const message = el("div", { "aria-live": "assertive" });
  const where = filterFields(filters, "build");
  const matchButton = el("button", { type: "submit", class: "button button-primary button-large" },
    "See my job matches");

  // The preview: a picture of page 1, made by the server from the same answers as the files
  const previewImage = el("img", { class: "preview-page", alt: "", hidden: true });
  const previewStatus = el("p", { class: "small muted preview-status", "aria-live": "polite" },
    "Your resume appears here as you fill in the form.");
  const largerButton = el("button", { type: "button", class: "button-link preview-larger",
    hidden: true, onclick: () => showDialog(el("div", {},
      el("h2", { id: "dialog-title" }, "Your resume, page 1"),
      el("img", { class: "preview-full", src: previewImage.src, alt: previewImage.alt }))) },
  "View larger");
  let previewTimer = null;
  let previewRun = 0;

  async function updatePreview() {
    const run = ++previewRun;
    previewStatus.textContent = "Updating...";
    try {
      const preview = await api.buildResume(answersToDraft(answers), "preview");
      if (run !== previewRun || !previewImage.isConnected) return;
      previewImage.src = preview.image;
      previewImage.alt = `Page 1 of your resume${answers.name ? ` for ${answers.name}` : ""}`;
      previewImage.hidden = false;
      largerButton.hidden = false;
      previewStatus.textContent = preview.pages > 1
        ? `Page 1 of ${preview.pages}. Download it to see every page.` : "This is how it will look.";
    } catch (error) {
      if (run === previewRun) previewStatus.textContent = error.message;
    }
  }

  function changed() {
    clearTimeout(previewTimer);
    previewTimer = setTimeout(updatePreview, PREVIEW_DELAY_MS);
  }

  function problems() {
    const found = checkAnswers(answers);
    if (!found.length) return false;
    replace(message, alertBox("error", "Please fix this first:",
      el("ul", {}, found.map((p) => el("li", {},
        el("a", { href: `#${p.field}`, onclick: (event) => {
          event.preventDefault();
          document.getElementById(p.field)?.focus();
        } }, p.message))))));
    message.querySelector("a")?.focus();
    return true;
  }

  async function findMatches(event) {
    event.preventDefault();
    if (matchButton.disabled || problems()) return;
    const profile = answersToProfile(answers);
    const chosen = where.read();
    if (!chosen.location && profile.location) chosen.location = profile.location;
    replace(message, el("p", { class: "loading", role: "status" }, "Finding jobs that fit..."));
    matchButton.disabled = true;
    try {
      const result = await api.recommendProfile(profile, chosen);
      onResults(result, profile, chosen);
    } catch (error) {
      replace(message, alertBox("error", error instanceof ApiError ? error.message
        : "Something went wrong. Please try again."));
    } finally {
      matchButton.disabled = false;
    }
  }

  async function download(format, button) {
    if (problems()) return;
    button.disabled = true;
    try {
      const response = await api.buildResume(answersToDraft(answers), format);
      const name = await saveFile(response, `Resume.${format}`);
      replace(message, null);
      toast(`Downloaded ${name}.`);
    } catch (error) {
      replace(message, alertBox("error", error.message));
    } finally {
      button.disabled = false;
    }
  }

  async function saveToAccount(button) {
    if (problems()) return;
    button.disabled = true;
    try {
      const me = await loadMe();
      if (me.resume && !window.confirm("Replace the resume saved in your account with this "
        + "one? The old file and what was read from it will be deleted.")) return;
      replace(message, el("p", { class: "loading", role: "status" }, "Saving to your account..."));
      // The formatted Word file is kept, so it can be downloaded and edited later
      const response = await api.buildResume(answersToDraft(answers), "docx");
      const blob = await response.blob();
      const name = answers.name.trim() ? `Resume - ${answers.name.trim()}.docx` : "Resume.docx";
      await api.storeResume(new File([blob], name, { type: blob.type }));
      // Keep exactly the answers, rather than what a reader makes of the file
      await api.saveProfile(answersToProfile(answers));
      forgetMe();
      replace(message, null);
      toast("Saved to your account. Your matches are on Find jobs.");
      goTo(MATCH_ROUTE);
    } catch (error) {
      if (error.status !== 401) replace(message, alertBox("error", error.message));
    } finally {
      button.disabled = false;
    }
  }

  const contact = el("div", {},
    el("div", { class: "builder-grid" },
      textField("contact-name", "Your name", answers.name, (v) => { answers.name = v; },
        { autocomplete: "name", maxlength: LIMITS.name }),
      textField("contact-city", "City", answers.city, (v) => { answers.city = v; },
        { autocomplete: "address-level2" }),
      textField("contact-phone", "Phone", answers.phone, (v) => { answers.phone = v; },
        { autocomplete: "tel", type: "tel", maxlength: 60 }),
      textField("contact-email", "Email", answers.email, (v) => { answers.email = v; },
        { autocomplete: "email", type: "email" })),
    areaField("summary", "Summary", answers.summary, (v) => { answers.summary = v; },
      { hint: "Two or three sentences about you, for example: Dependable cashier with three "
          + "years of experience who enjoys helping customers.",
      maxlength: LIMITS.summary }));

  const education = el("div", { class: "builder-grid" },
    selectField("edu-level", "Highest education", EDUCATION_LEVELS, answers.education.level,
      (v) => { answers.education.level = v; changed(); }),
    textField("edu-field", "Subject or program", answers.education.field,
      (v) => { answers.education.field = v; }),
    textField("edu-school", "School", answers.education.school,
      (v) => { answers.education.school = v; }),
    selectField("edu-year", "Year finished", [["", "Year"], ...yearChoices().map((y) => [y, y])],
      answers.education.year, (v) => { answers.education.year = v; changed(); }));

  // A session means sign-in is on, even before the server check has answered
  const signedIn = Boolean(getSession()) && accounts.enabled !== false;
  const pdfButton = el("button", { type: "button", class: "button button-primary" },
    "Download PDF");
  const wordButton = el("button", { type: "button", class: "button button-secondary" },
    "Download Word");
  pdfButton.addEventListener("click", () => download("pdf", pdfButton));
  wordButton.addEventListener("click", () => download("docx", wordButton));
  const saveButton = signedIn ? el("button", { type: "button", class: "button button-secondary" },
    "Save as my resume") : null;
  if (saveButton) saveButton.addEventListener("click", () => saveToAccount(saveButton));

  const steps = el("div", { class: "builder-steps" },
    el("section", { class: "card builder-step", "aria-labelledby": "step-jobs" },
      el("h2", { id: "step-jobs", class: "card-title" }, "1. Jobs you have had"),
      el("p", { class: "muted" }, "Paid jobs, part-time work, volunteering, or caring for "
        + "family all count. Start with the most recent."),
      jobsEditor(changed)),
    el("section", { class: "card builder-step", "aria-labelledby": "step-skills" },
      el("h2", { id: "step-skills", class: "card-title" }, "2. Skills and licenses"),
      chipEditor(answers, "skills", "Skills", "Type a skill, e.g. Forklift",
        { idPrefix: "build", suggestions: SKILL_SUGGESTIONS, emptyText: "None added yet",
          limit: LIMITS.skills, onChange: changed }),
      chipEditor(answers, "certifications", "Licenses and certificates",
        "Type one, e.g. CDL Class A",
        { idPrefix: "build", suggestions: LICENSE_SUGGESTIONS, emptyText: "None added yet",
          limit: LIMITS.certifications, onChange: changed })),
    el("section", { class: "card builder-step", "aria-labelledby": "step-school" },
      el("h2", { id: "step-school", class: "card-title" }, "3. Education"),
      education),
    el("section", { class: "card builder-step", "aria-labelledby": "step-extra" },
      el("h2", { id: "step-extra", class: "card-title" },
        "4. Projects and awards ", el("span", { class: "optional" }, "(optional)")),
      el("p", { class: "muted" }, "Projects can be from work, school, volunteering, or on your "
        + "own. Skip this step if you have none. These show on your resume only."),
      el("h3", { class: "builder-sub" }, "Projects"),
      listEditor({ items: answers.projects, noun: "project", emptyItem: emptyProject,
        fields: (item, i) => projectFields(item, i, changed), limit: LIMITS.projects,
        onChange: changed, idPrefix: "project" }),
      el("h3", { class: "builder-sub" }, "Awards"),
      listEditor({ items: answers.awards, noun: "award", emptyItem: emptyAward,
        fields: (item, i) => awardFields(item, i, changed), limit: LIMITS.awards,
        onChange: changed, idPrefix: "award" })),
    el("section", { class: "card builder-step", "aria-labelledby": "step-contact" },
      el("h2", { id: "step-contact", class: "card-title" }, "5. Your name, contact, and summary"),
      el("p", { class: "muted" }, "These go at the top of your resume. They are not used to "
        + "find matches."),
      contact),
    el("section", { class: "card builder-step", "aria-labelledby": "step-where" },
      el("h2", { id: "step-where", class: "card-title" }, "6. Where you want to work"),
      where.fields,
      message,
      el("div", { class: "builder-actions" }, matchButton)));

  const previewPanel = el("aside", { class: "card preview-panel", "aria-labelledby": "preview-title" },
    el("h2", { id: "preview-title", class: "card-title" }, "Your resume"),
    el("div", { class: "preview-frame" }, previewImage, previewStatus, largerButton),
    el("div", { class: "preview-actions" }, pdfButton, wordButton, saveButton),
    el("p", { class: "small muted" }, "To make the file, your answers are sent to JobConnect, "
      + "which makes it and keeps nothing"
      + (signedIn ? ", unless you choose Save as my resume" : "") + "."));

  const form = el("form", { class: "builder", novalidate: true }, steps, previewPanel);
  form.addEventListener("submit", findMatches);
  // Typing anywhere (and chip and job changes, through changed()) updates the preview
  form.addEventListener("input", changed);

  replace(main,
    el("section", { class: "hero" },
      el("div", { class: "container container-narrow" },
        el("p", { class: "back" }, el("a", { href: "#/upload" }, "I have a resume to upload")),
        el("h1", { tabindex: "-1" }, "No resume? Answer a few questions"),
        el("p", { class: "lead" }, "Tell us about your work, skills, and schooling. We will "
          + "find jobs that fit, and fill in a resume you can download as a PDF or Word file."))),
    el("div", { class: "container page" }, form));
  updatePreview();
}
