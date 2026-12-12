// Find jobs: one page for everyone. Without a resume it lists every open job, newest first.
// Adding a resume (a file, a sample, or the builder's answers) ranks the same jobs for it at
// once, and the search box keeps working on the ranked list. Signed in with a saved resume,
// the jobs are ranked for it from the start.

import { api, ApiError, getSession } from "./api.js";
import { ACCOUNT_ROUTE, accounts, forgetMe, loadMe } from "./account.js";
import {
  browseQuery, EDUCATION_CHOICES, EXPERIENCE_CHOICES, experienceChoice, JOB_TYPE_CHOICES,
  jobFilterParams, PAGE_SIZE, resumeFactsText, snippet, summaryText, updatedText,
} from "./browse-model.js";
import { BUILD_ROUTE } from "./builder.js";
import {
  alertBox, applyLink, badges, companyBadge, editableProfile, facts, jobFactsLine, occupationsList,
  postingDetails, profileEditor, resultsList, toast, warningsList,
} from "./components.js";
import { el, replace } from "./dom.js";
import { checkFile, formatDateTime, formatSize, MAX_FILE_MB } from "./format.js";
import { saveButton, syncSaveButtons } from "./saved.js";

// Made-up people (copies of the backend's test resumes), for trying the site in one click
const SAMPLES = [
  ["nurse", "Nurse"],
  ["truck-driver", "Truck driver"],
  ["data-analyst", "Data analyst"],
  ["software-engineer", "Software engineer"],
];
// The API returns at most this many ranked matches
const MAX_MATCHES = 50;

// Kept in memory only: the resume and what was read from it are gone when the tab closes
export const jobsState = {
  filters: {
    q: "", location: "", radius_miles: 25, include_remote: true, remote_only: false,
    // What the person qualifies for and wants (see browse-model.js); not saved anywhere
    education: "", experience_years: "", job_types: [], stated_only: false,
  },
  // The search box was filled from the saved email settings once (signed in)
  filtersFromSaved: false,
  // A resume ranked in this tab: { source: "upload" | "sample" | "builder", name, file,
  // profile, changed, canSave }. It takes the place of a saved resume until cleared.
  resume: null,
  result: null,
  // Signed in with a saved resume, the person chose to see all jobs instead
  showAll: false,
  // Move to the resume box after the page is drawn (from "I have a resume to upload")
  focusResume: false,
  busy: false,
};

/** Use the builder's answers: called when the builder finds matches. */
export function useBuilderResult(result, profile, filters) {
  jobsState.resume = {
    source: "builder", name: "Your answers", file: null,
    profile: editableProfile(profile), changed: false, canSave: false,
  };
  jobsState.result = result;
  jobsState.showAll = false;
  Object.assign(jobsState.filters, {
    location: filters.location || "",
    radius_miles: filters.radius_miles ?? null,
    include_remote: filters.include_remote,
    remote_only: filters.remote_only,
  });
}

/** Filters for the ranking endpoints: every field, so nothing is filled in by the server. */
function rankFilters(filters, maxResults) {
  const location = (filters.location || "").trim();
  return {
    q: (filters.q || "").trim() || null,
    location: filters.remote_only ? "" : location,
    radius_miles: !filters.remote_only && location && filters.radius_miles
      ? filters.radius_miles : null,
    include_remote: filters.include_remote,
    remote_only: filters.remote_only,
    max_results: maxResults,
    ...jobFilterParams(filters),
  };
}

/** " 312 more are hidden by your filters." */
function hiddenText(hidden) {
  if (!hidden) return "";
  return ` ${hidden.toLocaleString("en-US")} more ${hidden === 1 ? "is" : "are"} hidden by `
    + "your education, experience, or job type filters.";
}

function selectField(id, label, choices, value) {
  const select = el("select", { id },
    choices.map(([optionValue, text]) =>
      el("option", { value: optionValue, selected: String(optionValue) === String(value ?? "") },
        text)));
  return [select, el("div", { class: "field" }, el("label", { for: id }, label), select)];
}

// -- pieces ---------------------------------------------------------------------------------

function searchForm(onSearch) {
  const filters = jobsState.filters;
  const q = el("input", {
    type: "search", id: "jobs-q", name: "q", maxlength: "100", value: filters.q,
    placeholder: "e.g. nurse, truck driver, cashier", autocomplete: "off",
  });
  const city = el("input", {
    type: "text", id: "jobs-location", name: "location", maxlength: "100",
    value: filters.location, placeholder: "e.g. Jackson or 39201", autocomplete: "off",
  });
  const distance = el("select", { id: "jobs-distance", name: "radius_miles" },
    [["", "That town only"], [10, "Within 10 miles"], [25, "Within 25 miles"],
      [50, "Within 50 miles"], [100, "Within 100 miles"]].map(([value, text]) =>
      el("option", { value, selected: String(value) === String(filters.radius_miles ?? "") },
        text)));
  const includeRemote = el("input", {
    type: "checkbox", id: "jobs-remote", checked: filters.include_remote,
  });
  const remoteOnly = el("input", {
    type: "checkbox", id: "jobs-remote-only", checked: filters.remote_only,
  });
  const syncDisabled = () => {
    city.disabled = distance.disabled = includeRemote.disabled = remoteOnly.checked;
  };
  remoteOnly.addEventListener("change", syncDisabled);
  syncDisabled();
  const submit = el("button", { type: "submit", class: "button button-primary" }, "Search jobs");
  const [education, educationField] = selectField("jobs-education", "My highest education",
    EDUCATION_CHOICES, filters.education);
  const [experience, experienceField] = selectField("jobs-experience", "My work experience",
    EXPERIENCE_CHOICES, filters.experience_years);
  const typeBoxes = JOB_TYPE_CHOICES.map(([value, text]) => [value, text, el("input", {
    type: "checkbox", id: `jobs-type-${value}`, value,
    checked: (filters.job_types || []).includes(value),
  })]);
  const statedOnly = el("input", {
    type: "checkbox", id: "jobs-stated-only", checked: filters.stated_only,
  });

  const form = el("form", { class: "card browse-search", role: "search", novalidate: true },
    el("div", { class: "browse-fields" },
      el("div", { class: "field browse-q" },
        el("label", { for: "jobs-q" }, "Job title or skill"), q),
      el("div", { class: "field" },
        el("label", { for: "jobs-location" }, "City or ZIP code"), city),
      el("div", { class: "field" },
        el("label", { for: "jobs-distance" }, "Distance"), distance),
      el("div", { class: "field browse-submit" }, submit)),
    el("div", { class: "browse-checks" },
      el("div", { class: "check-row" }, includeRemote,
        el("label", { for: "jobs-remote" }, "Include remote jobs")),
      el("div", { class: "check-row" }, remoteOnly,
        el("label", { for: "jobs-remote-only" }, "Remote jobs only"))),
    el("div", { class: "job-filters" },
      educationField,
      experienceField,
      el("fieldset", {},
        el("legend", {}, "Job type"),
        el("div", { class: "job-type-checks" },
          typeBoxes.map(([value, text, box]) => el("div", { class: "check-row" }, box,
            el("label", { for: `jobs-type-${value}` }, text)))),
        el("div", { class: "check-row" }, statedOnly,
          el("label", { for: "jobs-stated-only" },
            "Hide jobs that do not say (most do not)")))),
    el("p", { class: "small muted filters-note" },
      "Jobs that ask for more education or years than you choose are hidden. Jobs that do "
      + "not say are kept and marked \"Not stated\"."));

  // Copy the fields into the filters (also before a resume is ranked, so a choice made
  // without selecting Search still counts)
  form.readFilters = () => Object.assign(filters, {
    q: q.value.trim(),
    location: city.value.trim(),
    radius_miles: distance.value ? Number(distance.value) : null,
    include_remote: includeRemote.checked,
    remote_only: remoteOnly.checked,
    education: education.value,
    experience_years: experience.value,
    job_types: typeBoxes.filter(([, , box]) => box.checked).map(([value]) => value),
    stated_only: statedOnly.checked,
  });

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    form.readFilters();
    jobsState.filtersFromSaved = true; // the person's own choice from now on
    onSearch(submit);
  });
  return form;
}

function postingCard(item, index, { onOpen }) {
  const job = item.job;
  const headingId = `posting-${index}-title`;
  const open = () => onOpen(item);
  const text = snippet(job.description);
  const card = el("article", { class: "card job-card job-card-plain", "aria-labelledby": headingId },
    el("div", { class: "job-body" },
      el("div", { class: "job-top" },
        companyBadge(job),
        el("div", { class: "job-heading" },
          badges(job),
          el("h3", { class: "job-title" },
            el("button", { type: "button", class: "title-button", id: headingId, onclick: open },
              job.title)),
          job.company ? el("p", { class: "company" }, job.company) : null)),
      facts(job, { miles: item.distance_miles }),
      jobFactsLine(job, item.job_facts),
      text ? el("p", { class: "explanation clamp" }, text) : null,
      el("div", { class: "job-actions" },
        el("button", { type: "button", class: "button button-secondary", onclick: open },
          "See details",
          el("span", { class: "visually-hidden" }, ` for ${job.title}`)),
        applyLink(job),
        saveButton({ job }))));
  card.addEventListener("click", (event) => {
    if (event.target.closest("a, button, summary, input, label")) return;
    if (window.getSelection && String(window.getSelection())) return; // selecting text
    open();
  });
  return card;
}

// -- the page -------------------------------------------------------------------------------

/**
 * Draw the Find jobs page into main. showDialog opens any content in the job dialog,
 * showJob a ranked match's details; isCurrent says whether this page is still on screen.
 */
export function renderJobs(main, { showDialog, showJob, isCurrent = () => true }) {
  const signedIn = Boolean(getSession()) && accounts.enabled !== false;
  if (!signedIn) {
    draw(main, null, { showDialog, showJob, isCurrent });
    return;
  }
  replace(main, el("div", { class: "container page" },
    el("h1", { tabindex: "-1" }, "Find jobs"),
    el("p", { class: "loading", role: "status" }, "Loading...")));
  loadMe()
    .then((me) => {
      if (isCurrent()) draw(main, me, { showDialog, showJob, isCurrent });
    })
    .catch(() => {
      // An ended session (or a network problem) still shows every job
      if (isCurrent()) draw(main, null, { showDialog, showJob, isCurrent });
    });
}

function draw(main, me, { showDialog, showJob, isCurrent }) {
  const state = jobsState;
  const saved = me && me.resume ? me.resume : null;
  // Signed in with a saved resume: start the search box from the email settings, once
  if (saved && !state.filtersFromSaved) {
    const prefs = me.preferences || {};
    Object.assign(state.filters, {
      location: prefs.digest_location || "",
      include_remote: prefs.digest_include_remote ?? true,
      remote_only: prefs.digest_remote_only ?? false,
    });
    state.filtersFromSaved = true;
  }

  const heading = el("h1", { id: "jobs-title", tabindex: "-1" });
  const lead = el("p", { class: "lead" });
  const summary = el("p", { class: "browse-summary", "aria-live": "polite" });
  const resumeFacts = el("div", {});
  const warnings = el("div", {});
  const message = el("div", { "aria-live": "assertive" });
  const list = el("div", {});
  const more = el("div", { class: "browse-more" });
  const side = el("aside", { class: "jobs-side", "aria-label": "Your resume" });
  // On a phone the ranked jobs come first; this jumps to the resume and what was read
  const jump = el("button", {
    type: "button", class: "button button-secondary small-screen-only jobs-jump",
    onclick: () => {
      side.scrollIntoView();
      const target = side.querySelector("button, a, input");
      if (target) target.focus({ preventScroll: true });
    },
  }, "Your resume and what we read");
  const layout = el("div", { class: "container page jobs-layout" },
    el("section", { class: "jobs-main", "aria-labelledby": "jobs-title" },
      jump, summary, resumeFacts, warnings, message, list, more),
    side);
  let requestId = 0;
  let browseItems = [];
  let matchCount = PAGE_SIZE;

  // "local": a resume ranked in this tab; "saved": the account's resume; "all": every job
  function mode() {
    if (state.resume) return "local";
    if (saved && !state.showAll) return "saved";
    return "all";
  }

  function paintHeading() {
    const ranked = mode() !== "all";
    heading.textContent = ranked ? "Jobs ranked for your resume" : "Open jobs in Mississippi";
    lead.textContent = ranked
      ? "The best fits come first, each with the reasons. Search to narrow the list."
      : "Search every open job posted with MDES. Add your resume to rank them by how well "
        + "they fit you.";
    layout.classList.toggle("has-resume", ranked);
    jump.hidden = !ranked;
  }

  // -- the list ---------------------------------------------------------------------------

  function openPosting(item) {
    showDialog(postingDetails(item.job, {
      actions: (job) => saveButton({ job }),
      extra: el("div", {},
        alertBox("info", "Want to know how well you fit this job? ",
          el("p", {}, el("button", {
            type: "button", class: "button-link",
            onclick: () => {
              document.getElementById("job-dialog").close();
              focusResumeBox();
            },
          }, "Add your resume"), " to rank this job and the others for you."))),
    }));
    syncSaveButtons();
  }

  function paintRanked(result, profileWarnings = []) {
    const shown = result.matches.length;
    const when = formatDateTime(result.data_as_of);
    summary.textContent = `${shown} best ${shown === 1 ? "match" : "matches"} among `
      + `${summaryText(result.total_jobs_searched, state.filters)}.`
      + hiddenText(result.hidden_by_filters)
      + updatedText(when);
    paintResumeFacts(result);
    replace(warnings, warningsList([...(result.warnings || []), ...profileWarnings]));
    replace(list, resultsList(result, {
      onDetails: showJob, actions: saveButton,
      emptyText: "No open jobs match this search. Try fewer words, a larger distance, or "
        + "include remote jobs.",
    }));
    const canAsk = shown >= matchCount && matchCount < MAX_MATCHES;
    if (canAsk) {
      const button = el("button", { type: "button", class: "button button-secondary" },
        "Show more matches");
      button.addEventListener("click", () => {
        matchCount = Math.min(matchCount + PAGE_SIZE, MAX_MATCHES);
        loadRanked({ button });
      });
      replace(more, button);
    } else {
      replace(more, shown >= MAX_MATCHES ? el("p", { class: "muted small" },
        `These are the ${MAX_MATCHES} best matches. Search with words or a place to see `
        + "others.") : null);
    }
    syncSaveButtons();
  }

  // Offer the education and years the resume shows when those filters are not set yet
  function paintResumeFacts(result) {
    const filters = state.filters;
    const education = filters.education ? "" : result.resume_education || "";
    const years = filters.experience_years ? "" : experienceChoice(result.resume_years);
    const text = resumeFactsText(education || null, years ? result.resume_years : null,
      education ? result.resume_studying : null, result.resume_studying_year);
    if (!text) {
      replace(resumeFacts, null);
      return;
    }
    const use = el("button", { type: "button", class: "button button-secondary" },
      "Hide jobs that ask for more");
    use.addEventListener("click", async () => {
      if (education) filters.education = education;
      if (years) filters.experience_years = years;
      const educationSelect = document.getElementById("jobs-education");
      const experienceSelect = document.getElementById("jobs-experience");
      if (educationSelect) educationSelect.value = filters.education;
      if (experienceSelect) experienceSelect.value = filters.experience_years;
      use.disabled = true;
      matchCount = PAGE_SIZE;
      await loadRanked();
    });
    replace(resumeFacts, el("div", { class: "resume-facts" },
      el("p", { class: "small" }, `Your resume shows ${text}.`), use));
  }

  function paintBrowse(page, { append }) {
    const total = page.total;
    const start = append ? browseItems.length : 0;
    browseItems = append ? browseItems.concat(page.jobs) : page.jobs;
    const when = formatDateTime(page.data_as_of);
    summary.textContent = `${summaryText(total, state.filters)}.${hiddenText(page.hidden_by_filters)}`
      + updatedText(when);
    replace(resumeFacts, null);
    replace(warnings, warningsList(page.warnings));
    const cards = page.jobs.map((item, i) =>
      el("li", {}, postingCard(item, start + i, { onOpen: openPosting })));
    if (append) {
      list.querySelector("ol").append(...cards);
    } else {
      replace(list, browseItems.length ? el("ol", { class: "job-list" }, cards)
        : alertBox("info", "No open jobs match this search. Try fewer words, a larger "
          + "distance, or include remote jobs."));
    }
    if (browseItems.length < total) {
      const button = el("button", { type: "button", class: "button button-secondary" },
        "Show more jobs");
      button.addEventListener("click", () => loadBrowse({ append: true, button }));
      replace(more, el("p", { class: "muted small" },
        `Showing ${browseItems.length.toLocaleString("en-US")} of `
        + `${total.toLocaleString("en-US")}.`), button);
    } else {
      replace(more, browseItems.length > PAGE_SIZE
        ? el("p", { class: "muted small" }, "That is every job for this search.") : null);
    }
    syncSaveButtons();
    if (append && cards.length) cards[0].querySelector(".title-button").focus();
  }

  function loading(text) {
    replace(message, el("p", { class: "loading", role: "status" }, text));
  }

  function failed(id, error, button, buttonText) {
    if (id !== requestId || !isCurrent()) return;
    if (button) {
      button.disabled = false;
      button.textContent = buttonText;
    }
    replace(message, alertBox("error", error instanceof ApiError ? error.message
      : "The jobs could not be loaded. Please try again."));
  }

  async function loadBrowse({ append = false, button = null } = {}) {
    const id = ++requestId;
    if (button) {
      button.disabled = true;
      button.textContent = "Loading...";
    } else {
      replace(more, null);
      loading("Loading jobs...");
    }
    try {
      const page = await api.browseJobs(browseQuery(state.filters,
        append ? browseItems.length : 0));
      if (id !== requestId || !isCurrent()) return;
      replace(message, null);
      paintBrowse(page, { append });
    } catch (error) {
      failed(id, error, button, "Show more jobs");
    }
  }

  async function loadRanked({ button = null } = {}) {
    const id = ++requestId;
    if (button) {
      button.disabled = true;
      button.textContent = "Loading...";
    } else {
      loading("Ranking jobs for your resume...");
    }
    try {
      const filters = rankFilters(state.filters, matchCount);
      const result = mode() === "saved"
        ? await api.myRecommendations(filters)
        : await api.recommendProfile(state.resume.profile, filters);
      if (id !== requestId || !isCurrent()) return;
      replace(message, null);
      if (mode() === "local") {
        // The profile endpoint does not send the profile back; keep the edited copy
        state.result = { ...result, profile: state.resume.profile };
        state.resume.changed = false;
        paintSide();
      } else {
        replace(side, savedBox(result));
      }
      paintRanked(result, mode() === "local" ? state.resume.profile.warnings || [] : []);
    } catch (error) {
      failed(id, error, button, "Show more matches");
    }
  }

  function load() {
    paintHeading();
    if (mode() === "all") return loadBrowse();
    return loadRanked();
  }

  // -- adding a resume --------------------------------------------------------------------

  async function useFile(file, { sample = false } = {}, note) {
    if (state.busy) return;
    const problem = checkFile(file);
    if (problem) {
      replace(note, alertBox("error", problem));
      return;
    }
    // Signed in without a saved resume, the resume is kept in the account (samples never
    // are). With one saved already, a new file ranks once; saving it is a separate choice.
    const keep = Boolean(me) && !saved && !sample;
    state.busy = true;
    replace(note, el("p", { class: "loading", role: "status" }, keep
      ? "Saving and reading your resume..." : "Reading your resume..."));
    const id = ++requestId;
    loading("Reading your resume and ranking the jobs. This can take up to a minute.");
    try {
      if (keep) {
        await api.storeResume(file);
        forgetMe();
        state.resume = null;
        state.showAll = false;
        toast("Your resume is saved to your account.");
        if (isCurrent()) renderAgain();
        return;
      }
      matchCount = PAGE_SIZE;
      form.readFilters();
      const result = await api.recommend(file, rankFilters(state.filters, matchCount));
      state.resume = {
        source: sample ? "sample" : "upload", name: file.name, file: sample ? null : file,
        profile: editableProfile(result.profile), changed: false,
        canSave: Boolean(me) && !sample,
      };
      state.result = result;
      if (id !== requestId || !isCurrent()) return;
      replace(message, null);
      paintHeading();
      paintSide();
      paintRanked(result, state.resume.profile.warnings || []);
      heading.focus();
    } catch (error) {
      if (!isCurrent()) return;
      replace(note, alertBox("error", error instanceof ApiError ? error.message
        : "Something went wrong. Please try again."));
      replace(message, null);
      if (id === requestId && mode() === "all" && !list.childElementCount) loadBrowse();
    } finally {
      state.busy = false;
    }
  }

  async function pickSample(name, label, note) {
    try {
      const response = await fetch(`samples/${name}.txt`);
      if (!response.ok) throw new Error(String(response.status));
      const text = await response.text();
      await useFile(new File([text], `Sample resume - ${label}.txt`, { type: "text/plain" }),
        { sample: true }, note);
    } catch {
      replace(note, alertBox("error", "The sample resume could not be loaded."));
    }
  }

  /** A file picker (a drop area, or a plain button) that ranks as soon as a file is chosen. */
  function filePicker(note, { compact = false, idSuffix = "" } = {}) {
    const inputId = `resume-file${idSuffix}`;
    const input = el("input", {
      type: "file", id: inputId, accept: ".pdf,.docx,.txt", class: "file-input",
      "aria-describedby": `${inputId}-help`,
    });
    input.addEventListener("change", () => {
      const file = input.files[0];
      input.value = ""; // the same file can be chosen again
      if (file) useFile(file, {}, note);
    });
    const help = `PDF, Word (.docx), or text file, up to ${MAX_FILE_MB} MB.`;
    if (compact) {
      return [input, el("label", { for: inputId, class: "button button-secondary full" },
        "Use a different resume"), el("span", { id: `${inputId}-help`, class: "visually-hidden" },
        help)];
    }
    const drop = el("label", { for: inputId, class: "dropzone dropzone-compact" },
      el("span", { class: "dropzone-title" }, "Choose your resume"),
      el("span", { class: "dropzone-help", id: `${inputId}-help` }, `or drag it here. ${help}`));
    for (const type of ["dragenter", "dragover"]) {
      drop.addEventListener(type, (event) => {
        event.preventDefault();
        drop.classList.add("dropzone-over");
      });
    }
    for (const type of ["dragleave", "drop"]) {
      drop.addEventListener(type, () => drop.classList.remove("dropzone-over"));
    }
    drop.addEventListener("drop", (event) => {
      event.preventDefault();
      const file = event.dataTransfer.files[0];
      if (file) useFile(file, {}, note);
    });
    return [input, drop];
  }

  function addResumeBox() {
    const note = el("div", { "aria-live": "assertive" });
    return el("section", { class: "card callout resume-box", id: "resume-box",
      "aria-labelledby": "resume-box-title" },
    el("h2", { id: "resume-box-title" }, "Rank these jobs for your resume"),
    el("p", { class: "small" }, "We read your skills, experience, and education and put the "
      + "jobs that fit you best first, with the reasons."),
    filePicker(note),
    note,
    el("div", { class: "samples" },
      el("span", { class: "samples-label" }, "Or try a sample:"),
      SAMPLES.map(([name, label]) => el("button", {
        type: "button", class: "suggestion", onclick: () => pickSample(name, label, note),
      }, label, el("span", { class: "visually-hidden" }, " (made-up person)")))),
    el("p", { class: "no-resume" }, "No resume? ",
      el("a", { href: BUILD_ROUTE }, "Answer a few questions instead"), "."),
    saved ? el("button", {
      type: "button", class: "button button-secondary full",
      onclick: () => { state.showAll = false; renderAgain(); },
    }, "Rank for my saved resume") : null,
    el("p", { class: "privacy small" }, me
      ? (saved ? "A resume you add here ranks the jobs once. You can then save it in place of "
        + "your saved one." : "You are signed in, so the resume you add is saved to your "
        + "account and ranked again next time.")
      : "Your resume is read to rank the jobs and is not saved. If the AI resume reader is "
        + "used, your email address and phone number are removed before the text is sent."));
  }

  function savedBox(result) {
    const skills = (saved.profile && saved.profile.skills) || [];
    const note = el("div", { "aria-live": "assertive" });
    return [el("section", { class: "card side-card resume-box", id: "resume-box",
      "aria-labelledby": "resume-box-title" },
    el("h2", { id: "resume-box-title", class: "side-title" }, "Ranked for your saved resume"),
    el("p", { class: "saved-file" }, saved.filename),
    el("p", { class: "small muted" },
      `Uploaded ${formatDateTime(saved.uploaded_at)}. ${skills.length} `
      + `${skills.length === 1 ? "skill" : "skills"} found.`),
    el("ul", { class: "plain-list link-list" },
      el("li", {}, el("a", { href: ACCOUNT_ROUTE }, "Check or fix what we read"))),
    filePicker(note, { compact: true }),
    note,
    el("button", {
      type: "button", class: "button button-link show-all",
      onclick: () => { state.showAll = true; renderAgain(); },
    }, "Show all jobs instead")),
    occupationsList(result && result.occupations)];
  }

  function localBox() {
    const resume = state.resume;
    const fromBuilder = resume.source === "builder";
    const note = el("div", { "aria-live": "assertive" });
    const changedNote = el("p", { class: "small changed-note", hidden: !resume.changed },
      "You changed what was read. Select Update matches to see jobs for the changes.");
    const update = el("button", { type: "button", class: "button button-primary full" },
      "Update matches");
    update.addEventListener("click", async () => {
      update.disabled = true;
      try {
        matchCount = PAGE_SIZE;
        form.readFilters(); // the filter boxes count too, as with Search jobs
        await loadRanked();
      } finally {
        update.disabled = false;
      }
    });
    const editor = profileEditor(resume.profile, {
      idPrefix: "resume",
      onChange: () => {
        resume.changed = true;
        changedNote.hidden = false;
      },
    });
    const saveIt = resume.canSave && resume.file ? el("button", {
      type: "button", class: "button button-secondary full",
      onclick: async (event) => {
        const button = event.currentTarget;
        button.disabled = true;
        try {
          await api.storeResume(resume.file);
          forgetMe();
          state.resume = null;
          state.showAll = false;
          toast("Saved as your resume. It replaced the one in your account.");
          renderAgain();
        } catch (error) {
          button.disabled = false;
          if (error.status !== 401) replace(note, alertBox("error", error.message));
        }
      },
    }, "Save as my resume (replaces the saved one)") : null;
    return [
      el("section", { class: "card side-card resume-box", id: "resume-box",
        "aria-labelledby": "resume-box-title" },
      el("h2", { id: "resume-box-title", class: "side-title" },
        fromBuilder ? "Ranked for your answers" : "Ranked for your resume"),
      el("p", { class: "saved-file" }, resume.source === "sample"
        ? `${resume.name} (a made-up person)` : resume.name),
      fromBuilder
        ? el("a", { class: "button button-secondary full", href: BUILD_ROUTE }, "Change your answers")
        : filePicker(note, { compact: true }),
      note,
      saveIt,
      el("button", {
        type: "button", class: "button button-link show-all",
        onclick: () => {
          state.resume = null;
          state.result = null;
          if (saved) state.showAll = true;
          renderAgain();
        },
      }, saved ? "Show all jobs instead" : "Remove the resume and show all jobs")),
      el("section", { class: "card side-card", "aria-labelledby": "profile-title" },
        el("h2", { id: "profile-title", class: "side-title" },
          fromBuilder ? "Your answers" : "What we read from your resume"),
        el("p", { class: "small muted" },
          "Check this. If something is wrong or missing, fix it here and select Update matches."),
        editor, changedNote, update),
      occupationsList(state.result && state.result.occupations),
    ];
  }

  function paintSide() {
    if (mode() === "local") replace(side, localBox());
    else if (mode() === "saved") replace(side, savedBox(null));
    else replace(side, addResumeBox());
  }

  function focusResumeBox() {
    const box = document.getElementById("resume-box");
    if (!box) return;
    box.scrollIntoView({ behavior: "smooth", block: "start" });
    const target = box.querySelector("label.dropzone, label.button, button");
    if (target) target.focus({ preventScroll: true });
  }

  // Draw the page again with fresh account details (a saved resume may have been added or
  // replaced, which forgetMe() cleared)
  function renderAgain() {
    renderJobs(main, { showDialog, showJob, isCurrent });
  }

  const form = searchForm(async (submit) => {
    submit.disabled = true;
    matchCount = PAGE_SIZE;
    try {
      await load();
    } finally {
      submit.disabled = false;
    }
  });

  replace(main,
    el("section", { class: "hero" },
      el("div", { class: "container" }, heading, lead, form)),
    layout);
  paintHeading();
  paintSide();
  // A resume ranked earlier in this tab shows its results again without a new request
  if (mode() === "local" && state.result) {
    paintRanked(state.result, state.resume.profile.warnings || []);
  } else {
    load();
  }
  if (state.focusResume) {
    state.focusResume = false;
    // After the router has focused the page heading
    setTimeout(focusResumeBox, 0);
  }
}
