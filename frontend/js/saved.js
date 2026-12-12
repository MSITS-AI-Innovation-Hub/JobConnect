// Saved jobs: the Save button on job cards, and the "My jobs" page that tracks where the
// user is with each one. The status is the user's own record; JobConnect never applies.

import { api, getSession } from "./api.js";
import { accounts, askToSignIn, focusHeading } from "./account.js";
import {
  alertBox, applyLink, badges, companyBadge, facts, icon, postingDetails, toast,
} from "./components.js";
import { el, replace } from "./dom.js";
import { formatDate, matchLabel } from "./format.js";

export const SAVED_ROUTE = "#/saved";
export const STATUSES = [
  ["saved", "Saved", "Saved, not applied yet"],
  ["applied", "Applied", "I applied"],
  ["interviewing", "Interviewing", "I have an interview"],
  ["offer", "Offer", "I got an offer"],
  ["not_selected", "Not selected", "Not selected"],
];
const MAX_NOTE = 1000;

// job id -> saved entry, for the session in savedFor; null until loaded
let savedById = null;
let savedFor = null;
let loading = null;

/** The user's saved jobs, fetched once per sign-in and kept in step with every change. */
export function loadSaved() {
  const session = getSession();
  if (!session) return Promise.resolve(new Map());
  if (savedFor !== session.access_token) forgetSaved();
  if (savedById) return Promise.resolve(savedById);
  if (!loading) {
    const token = session.access_token;
    loading = api.savedJobs()
      .then((body) => {
        savedById = new Map(body.jobs.map((job) => [job.job_id, job]));
        savedFor = token;
        return savedById;
      })
      .finally(() => { loading = null; });
  }
  return loading;
}

export function forgetSaved() {
  savedById = null;
  savedFor = null;
}

window.addEventListener("jobconnect:session-cleared", forgetSaved);

// -- the Save button ----------------------------------------------------------------------

function paintSaveButtons(jobId) {
  const saved = Boolean(savedById && savedById.has(jobId));
  for (const button of document.querySelectorAll("button[data-save-job]")) {
    if (button.dataset.saveJob !== jobId) continue;
    button.setAttribute("aria-pressed", String(saved));
    button.classList.toggle("is-saved", saved);
    button.querySelector(".save-text").textContent = saved ? "Saved" : "Save";
  }
}

/** Repaint every Save button on the page once the saved list has loaded. */
export function syncSaveButtons() {
  if (!getSession() || !accounts.enabled) return;
  loadSaved()
    .then(() => {
      const ids = new Set([...document.querySelectorAll("button[data-save-job]")]
        .map((button) => button.dataset.saveJob));
      ids.forEach(paintSaveButtons);
    })
    .catch(() => {}); // the buttons stay as "Save"; pressing one tries again
}

async function toggleSave(match, button) {
  if (!getSession()) {
    askToSignIn("Sign in to save jobs and keep track of the ones you apply to.");
    return;
  }
  const jobId = match.job.id;
  button.disabled = true;
  try {
    await loadSaved();
    if (savedById.has(jobId)) {
      await api.unsaveJob(jobId);
      savedById.delete(jobId);
      toast("Removed from My jobs.");
    } else {
      const entry = await api.saveJob(jobId, { status: "saved", score: match.score });
      savedById.set(jobId, entry);
      toast("Saved to My jobs.", { link: { href: SAVED_ROUTE, text: "See My jobs" } });
    }
    paintSaveButtons(jobId);
  } catch (error) {
    if (error.status !== 401) toast(error.message, { kind: "error" });
  } finally {
    button.disabled = false;
  }
}

/** A Save toggle for a job card or its details; nothing when sign-in is off. */
export function saveButton(match) {
  if (!accounts.enabled) return null;
  const saved = Boolean(getSession() && savedById && savedById.has(match.job.id));
  const button = el("button", {
    type: "button", class: `button button-secondary save-button${saved ? " is-saved" : ""}`,
    "data-save-job": match.job.id, "aria-pressed": String(saved),
  }, icon("bookmark"), el("span", { class: "save-text" }, saved ? "Saved" : "Save"),
  el("span", { class: "visually-hidden" }, ` ${match.job.title}`));
  button.addEventListener("click", (event) => {
    event.stopPropagation();
    toggleSave(match, button);
  });
  return button;
}

// -- the My jobs page ---------------------------------------------------------------------

let filter = "all";

function statusText(status) {
  const found = STATUSES.find(([value]) => value === status);
  return found ? found[1] : status;
}

function counts(jobs) {
  const result = { all: jobs.length };
  for (const [value] of STATUSES) result[value] = jobs.filter((j) => j.status === value).length;
  return result;
}

function filterTabs(jobs, onPick) {
  const total = counts(jobs);
  const tabs = [["all", "All"], ...STATUSES.map(([value, short]) => [value, short])];
  return el("div", { class: "status-tabs", role: "group", "aria-label": "Show jobs by status" },
    tabs.map(([value, text]) => el("button", {
      type: "button", class: "status-tab", "aria-pressed": String(filter === value),
      onclick: () => onPick(value),
    }, text, el("span", { class: "status-count" }, String(total[value])))));
}

function savedCard(entry, { onChange, onRemove, onOpen }) {
  const job = entry.job || {
    id: entry.job_id, title: entry.title, company: entry.company, location: entry.location,
  };
  const gone = !entry.job;
  const closed = gone || (entry.job.status && entry.job.status !== "active");
  const id = `saved-${entry.job_id.replace(/[^a-zA-Z0-9_-]/g, "-")}`;
  const message = el("p", { class: "small muted saved-message", "aria-live": "polite" });

  const status = el("select", { id: `${id}-status` },
    STATUSES.map(([value, , long]) => el("option", { value, selected: value === entry.status },
      long)));
  status.addEventListener("change", () => onChange(entry, { status: status.value }, message));

  const note = el("textarea", { id: `${id}-note`, rows: "2", maxlength: String(MAX_NOTE),
    placeholder: "For example: who you talked to, or when to follow up" });
  note.value = entry.note || "";
  const saveNote = el("button", { type: "button", id: `${id}-save-note`,
    class: "button button-secondary button-small", onclick: () => onChange(entry, { note: note.value }, message) }, "Save note");

  const label = entry.score === null || entry.score === undefined ? null
    : matchLabel(entry.score);
  return el("article", { class: `card saved-card status-${entry.status}` },
    el("div", { class: "saved-top" },
      companyBadge(job),
      el("div", { class: "job-heading" },
        entry.job ? badges(entry.job) : null,
        el("h2", { class: "job-title" },
          gone ? el("span", {}, job.title)
            : el("button", { type: "button", class: "title-button", onclick: () => onOpen(entry) },
              job.title)),
        job.company ? el("p", { class: "company" }, job.company) : null),
      el("span", { class: `status-pill pill-${entry.status}` }, statusText(entry.status))),
    facts(job),
    el("p", { class: "small muted" },
      `Saved ${formatDate(entry.saved_at)}`,
      label ? ` · ${label.text} when saved` : ""),
    closed ? alertBox("warning", gone ? "This posting was removed from the job list."
      : "This job is no longer open.") : null,
    el("div", { class: "saved-fields" },
      el("div", { class: "field" },
        el("label", { for: `${id}-status` }, "Where you are"), status),
      el("div", { class: "field saved-note" },
        el("label", { for: `${id}-note` }, "Your note"), note,
        el("div", { class: "saved-note-row" }, saveNote, message))),
    el("div", { class: "job-actions" },
      entry.job ? applyLink(entry.job) : null,
      el("button", { type: "button", class: "button button-link remove-saved",
        onclick: () => onRemove(entry) }, "Remove",
      el("span", { class: "visually-hidden" }, ` ${job.title}`))));
}

export function renderMyJobs(main, { showDialog }) {
  const page = el("div", { class: "container container-narrow page" },
    el("h1", { tabindex: "-1" }, "My jobs"));
  replace(main, page);
  if (accounts.enabled === false) {
    page.append(alertBox("info", "Sign-in is not available, so jobs cannot be saved yet."));
    return;
  }
  if (!getSession()) {
    askToSignIn("Sign in to see the jobs you saved.");
    return;
  }
  const intro = el("p", { class: "lead" }, "Jobs you saved, and where you are with each one. "
    + "Only you can see this list.");
  const body = el("div", {}, el("p", { class: "loading", role: "status" }, "Loading your jobs..."));
  page.append(intro, body);

  function paint() {
    const jobs = [...savedById.values()];
    if (!jobs.length) {
      replace(body, el("section", { class: "card empty-state" },
        el("p", {}, "You have not saved any jobs yet."),
        el("p", { class: "muted" }, "On Find jobs, press Save on a job to keep it here and "
          + "track it from saved to applied to hired."),
        el("a", { class: "button button-primary", href: "#/" }, "Find jobs")));
      return;
    }
    const shown = filter === "all" ? jobs : jobs.filter((j) => j.status === filter);
    replace(body,
      filterTabs(jobs, (value) => { filter = value; paint(); }),
      shown.length
        ? el("ol", { class: "saved-list" }, shown.map((entry) => el("li", {},
          savedCard(entry, { onChange: change, onRemove: remove, onOpen: open }))))
        : el("p", { class: "muted" }, "No jobs with this status."));
  }

  async function change(entry, changes, message) {
    const next = { status: entry.status, note: entry.note, ...changes };
    message.textContent = "Saving...";
    try {
      const updated = await api.saveJob(entry.job_id, { status: next.status, note: next.note });
      savedById.set(entry.job_id, updated);
      // Repaint, then put focus back on the control that was used, and confirm beside it
      const focusId = document.activeElement && document.activeElement.id;
      paint();
      const again = focusId && document.getElementById(focusId);
      if (again) {
        again.focus();
        const live = again.closest(".saved-card").querySelector(".saved-message");
        if (live) live.textContent = "Saved.";
      } else {
        page.querySelector("h1").focus();
      }
    } catch (error) {
      if (error.status !== 401) message.textContent = error.message;
    }
  }

  async function remove(entry) {
    try {
      await api.unsaveJob(entry.job_id);
      savedById.delete(entry.job_id);
      paint();
      const heading = page.querySelector("h1");
      if (heading) heading.focus();
      toast(`Removed ${entry.title}.`);
    } catch (error) {
      if (error.status !== 401) toast(error.message, { kind: "error" });
    }
  }

  function open(entry) {
    showDialog(postingDetails(entry.job));
  }

  forgetSaved();
  loadSaved()
    .then(() => {
      if (!page.isConnected) return;
      paint();
      focusHeading(page);
    })
    .catch((error) => {
      if (error.status === 401 || !page.isConnected) return;
      replace(body, alertBox("error", error.message));
    });
}
