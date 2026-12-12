// Pieces shared by the search results and the account page.

import { jobFactsList } from "./browse-model.js";
import { bar, el, replace } from "./dom.js";
import { formatPosting } from "./posting-format.js";
import {
  addUnique,
  capitalize,
  checkStatus,
  formatDate,
  initials,
  levelWord,
  matchLabel,
  milesAway,
  partLabel,
  postedAgo,
  safeUrl,
  tagText,
  yearsText,
} from "./format.js";

// -- messages ---------------------------------------------------------------------------

export function alertBox(kind, message, extra) {
  return el("div", { class: `alert alert-${kind}`, role: kind === "error" ? "alert" : "status" },
    el("p", {}, message), extra || null);
}

/** A short message at the bottom of the window that goes away by itself. */
export function toast(message, { kind = "info", link = null } = {}) {
  let region = document.getElementById("toast-region");
  if (!region) {
    region = el("div", { id: "toast-region", class: "toast-region", "aria-live": "polite" });
  }
  // An open pop-up (modal dialog) covers the page, so the message goes inside it
  const host = document.querySelector("dialog[open]") || document.body;
  if (region.parentElement !== host) host.appendChild(region);
  const item = el("div", { class: `toast toast-${kind}`, role: kind === "error" ? "alert" : "status" },
    el("span", {}, message),
    link ? el("a", { href: link.href }, link.text) : null);
  region.appendChild(item);
  setTimeout(() => item.remove(), link ? 7000 : 4500);
}

export function warningsList(warnings) {
  const unique = [...new Set((warnings || []).filter(Boolean))];
  if (!unique.length) return null;
  return el("div", { class: "alert alert-info", role: "status" },
    el("p", { class: "alert-title" }, "Please note"),
    el("ul", {}, unique.map((w) => el("li", {}, w))));
}

// -- job cards --------------------------------------------------------------------------

const SVG_NS = "http://www.w3.org/2000/svg";

function svg(tag, attrs, ...children) {
  const node = document.createElementNS(SVG_NS, tag);
  for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
  for (const child of children) node.appendChild(child);
  return node;
}

// Small line icons (24x24) for the job facts
const ICONS = {
  place: "M12 21s-7-6.2-7-11.5A7 7 0 0 1 19 9.5C19 14.8 12 21 12 21zm0-9a2.5 2.5 0 1 0 0-5 2.5 2.5 0 0 0 0 5z",
  type: "M4 8h16v11H4zM9 8V5h6v3",
  where: "M3 11l9-7 9 7M5 10v10h14V10",
  date: "M5 6h14v14H5zM5 10h14M9 3v4M15 3v4",
  bookmark: "M6 3h12v18l-6-4.5L6 21z",
};

export function icon(name) {
  return svg("svg", { class: "icon", viewBox: "0 0 24 24", "aria-hidden": "true", focusable: "false" },
    svg("path", { d: ICONS[name] }));
}

/** A ring that fills with the score, with the match word inside. No number is shown. */
function matchRing(score, label, size = "large") {
  const radius = 34;
  const length = 2 * Math.PI * radius;
  const arc = svg("circle", { class: "ring-arc", cx: 40, cy: 40, r: radius });
  arc.style.strokeDasharray = `${length}`;
  arc.style.strokeDashoffset = `${length * (1 - Math.max(0, Math.min(1, score || 0)))}`;
  return el("div", { class: `ring ring-${size}`, role: "img", "aria-label": label.text },
    svg("svg", { viewBox: "0 0 80 80", "aria-hidden": "true", focusable: "false" },
      svg("circle", { class: "ring-track", cx: 40, cy: 40, r: radius }), arc),
    el("span", { class: "ring-word", "aria-hidden": "true" }, label.text.replace(" match", "")));
}

export function companyBadge(job) {
  return el("span", { class: "company-badge", "aria-hidden": "true" }, initials(job.company));
}

export function facts(job, { withDate = false, miles = null } = {}) {
  const away = milesAway(miles);
  const items = [
    ["place", job.location && away ? `${job.location} (${away})` : job.location],
    ["type", tagText(job.employment_type)],
    ["where", tagText(job.remote_type)],
    withDate ? ["date", formatDate(job.posted_at)] : null,
  ].filter((item) => item && item[1]);
  if (!items.length) return null;
  return el("ul", { class: "facts-row", "aria-label": "About this job" },
    items.map(([name, text]) => el("li", {}, icon(name), el("span", {}, text))));
}

// Job types the facts row already shows (from the job feed)
const SHOWN_TYPES = new Set(["full-time", "part-time", "full-or-part-time"]);

/** "Education: Bachelor's degree · Experience: 3+ years · Job type: Not stated" */
export function jobFactsLine(job, jobFacts) {
  const shown = SHOWN_TYPES.has(job.employment_type)
    && !((jobFacts && jobFacts.job_types) || []).includes("internship");
  const items = jobFactsList(jobFacts).filter(([name]) => !(shown && name === "Job type"));
  if (!items.length) return null;
  return el("dl", { class: "asks-for", "aria-label": "What the posting asks for" },
    items.map(([name, value]) => el("div", { class: value === "Not stated" ? "unstated" : null },
      el("dt", {}, `${name}:`), el("dd", {}, value))));
}

export function badges(job) {
  const posted = postedAgo(job.posted_at);
  return el("ul", { class: "badges" },
    posted ? el("li", { class: "badge" }, posted) : null,
    job.is_synthetic ? el("li", { class: "badge badge-sample" }, "Sample data") : null,
    job.status && job.status !== "active" ? el("li", { class: "badge badge-closed" }, "Closed")
      : null);
}

/** The few quick checks shown next to the score: skills, then degree, experience, licenses. */
function highlights(match, limit = 4) {
  const items = [];
  const asked = match.matched_skills.length + match.missing_skills.length;
  if (asked) {
    items.push({
      tone: match.missing_skills.length ? (match.matched_skills.length ? "partly" : "no") : "yes",
      text: `${match.matched_skills.length} of ${asked} ${asked === 1 ? "skill" : "skills"}`,
    });
  }
  for (const check of match.requirement_checks || []) {
    items.push({
      tone: check.status === "met" ? "yes" : check.status === "not_met" ? "no" : "unknown",
      text: capitalize(check.name),
    });
  }
  return items.slice(0, limit);
}

const HIGHLIGHT_WORDS = {
  yes: "you have it", partly: "you have some", no: "not in your resume",
  unknown: "not found in your resume",
};

function highlightList(match, limit) {
  const items = highlights(match, limit);
  if (!items.length) return null;
  return el("ul", { class: "highlights" }, items.map((item) =>
    el("li", { class: `hl hl-${item.tone}` }, item.text,
      el("span", { class: "visually-hidden" }, `: ${HIGHLIGHT_WORDS[item.tone]}`))));
}

function chips(items, tone) {
  if (!items || !items.length) return null;
  return el("ul", { class: `chips ${tone || ""}` }, items.map((s) => el("li", { class: "chip" }, s)));
}

function scoreParts(match) {
  const parts = [
    ["Meaning of the resume and posting", match.semantic_similarity],
    ["Skills", match.skill_match],
    ["Requirements", match.requirements_match],
  ];
  return el("dl", { class: "parts" }, parts.map(([name, value]) => [
    el("dt", {}, name),
    el("dd", {},
      value === null || value === undefined
        ? el("span", { class: "muted" }, "Nothing to compare")
        : [bar(value, `${name}: ${partLabel(value)}`), el("span", { class: "part-word" },
          partLabel(value))]),
  ]), occupationPart(match), titlePart(match), levelPart(match));
}

/** Kind of work: shown only when the resume matched occupations and the job has a code. */
function occupationPart(match) {
  const value = match.occupation_fit;
  if (value === null || value === undefined) return null;
  return [el("dt", {}, "Kind of work"), el("dd", {}, value > 0
    ? [bar(value, `Kind of work: ${partLabel(value)}`), el("span", { class: "part-word" },
      partLabel(value))]
    : el("span", { class: "muted" }, "Not one of your matched occupations"))];
}

/** How close the job title is to the roles in the resume (absent for older API answers). */
function titlePart(match) {
  const value = match.title_match;
  if (value === null || value === undefined) return null;
  return [el("dt", {}, "Job title"), el("dd", {},
    bar(value, `Job title: ${partLabel(value)}`),
    el("span", { class: "part-word" }, partLabel(value)))];
}

/** A "Job level" line when the score was lowered for a level that does not fit. */
function levelPart(match) {
  const word = levelWord(match);
  if (!word) return null;
  return [el("dt", {}, "Job level"), el("dd", {}, el("span", { class: "part-word" }, word))];
}

function checksList(checks) {
  if (!checks || !checks.length) return null;
  return el("ul", { class: "checks" }, checks.map((check) => {
    const status = checkStatus(check.status);
    return el("li", { class: `check check-${status.tone}` },
      el("span", { class: "check-status" }, status.text),
      el("span", { class: "check-detail" }, check.detail));
  }));
}

export function applyLink(job, className = "button button-primary") {
  const url = safeUrl(job.apply_url);
  if (!url) return null;
  return el("a", {
    class: className, href: url, target: "_blank", rel: "noopener noreferrer",
  }, "View and apply", el("span", { class: "visually-hidden" }, ` for ${job.title} (opens a new tab)`));
}

/** "You have" and "Missing" skills as short lists; the full sentence is in the details. */
function skillLine(title, items, tone, limit) {
  if (!items.length) return null;
  const shown = items.slice(0, limit);
  const more = items.length - shown.length;
  return el("div", { class: "skill-line" },
    el("span", { class: "skill-line-title" }, title),
    el("ul", { class: `chips ${tone}` },
      shown.map((item) => el("li", { class: "chip" }, item)),
      more > 0 ? el("li", { class: "chip chip-more" }, `+${more} more`) : null));
}

function skillSummary(match) {
  const missing = [...match.missing_skills];
  const lines = [
    skillLine("You have", match.matched_skills, "chips-yes", 6),
    skillLine("Missing", missing, "chips-no", 4),
  ].filter(Boolean);
  if (lines.length) return el("div", { class: "skill-summary" }, lines);
  // A posting with no listed skills: show the plain explanation instead
  return match.explanation ? el("p", { class: "explanation clamp" }, match.explanation) : null;
}

function otherOpenings(match) {
  return match.other_openings || [];
}

function otherOpeningsCount(match) {
  return Math.max(match.other_openings_count || 0, otherOpenings(match).length);
}

/** "Also open in 3 other places" under a card whose job is posted at several places. */
function otherOpeningsNote(match) {
  const count = otherOpeningsCount(match);
  if (!count) return null;
  return el("p", { class: "other-openings-note" },
    `Also open in ${count} other ${count === 1 ? "place" : "places"}`);
}

/** The other places the same job is posted, each with its own apply link. */
function otherOpeningsSection(match) {
  const others = otherOpenings(match);
  if (!others.length) return null;
  const count = otherOpeningsCount(match);
  const hidden = count - others.length;
  // Folded when long, so the posting itself stays close
  return el("details", { class: "why other-openings-box", open: others.length <= 3 },
    el("summary", {}, `Same job at ${count} other ${count === 1 ? "place" : "places"}`),
    el("ul", { class: "other-openings" },
      others.map((other) => {
        const away = milesAway(other.distance_miles);
        const place = [other.location || "Place not listed", away ? `(${away})` : null]
          .filter(Boolean).join(" ");
        const url = safeUrl(other.apply_url);
        return el("li", {},
          el("span", {}, place),
          url ? el("a", { href: url, target: "_blank", rel: "noopener noreferrer" },
            "View and apply",
            el("span", { class: "visually-hidden" }, ` for ${other.title} in ${place} (opens a new tab)`))
            : null);
      }),
      hidden > 0 ? el("li", { class: "muted" }, `and ${hidden} more, ranked lower`) : null));
}

/** One job in the list. The whole card opens the details; the title is the keyboard target. */
export function jobCard(match, index, { onDetails, actions } = {}) {
  const job = match.job;
  const label = matchLabel(match.score);
  const headingId = `job-${index}-title`;
  const open = () => onDetails && onDetails(match);
  const card = el("article", { class: `card job-card tone-${label.tone}`, "aria-labelledby": headingId },
    el("div", { class: "job-body" },
      el("div", { class: "job-top" },
        companyBadge(job),
        el("div", { class: "job-heading" },
          badges(job),
          el("h3", { class: "job-title" },
            el("button", { type: "button", class: "title-button", id: headingId, onclick: open },
              job.title)),
          job.company ? el("p", { class: "company" }, job.company) : null)),
      facts(job, { miles: match.distance_miles }),
      jobFactsLine(job, match.job_facts),
      otherOpeningsNote(match),
      skillSummary(match),
      el("div", { class: "job-actions" },
        el("button", { type: "button", class: "button button-secondary", onclick: open },
          "See details",
          el("span", { class: "visually-hidden" }, ` for ${job.title}`)),
        applyLink(job),
        actions ? actions(match) : null)),
    el("div", { class: `match-panel match-${label.tone}` },
      matchRing(match.score, label),
      el("p", { class: "match-panel-label" }, label.text),
      highlightList(match, 3)));
  // A click anywhere else on the card opens the details too, like the title
  card.addEventListener("click", (event) => {
    if (event.target.closest("a, button, summary, input, label")) return;
    if (window.getSelection && String(window.getSelection())) return; // selecting text
    open();
  });
  return card;
}

/** Everything about one match: why it fits, what it asks for, and the full posting. */
export function jobDetails(match, { actions } = {}) {
  const job = match.job;
  const label = matchLabel(match.score);
  const missingCount = match.missing_skills.length;
  return el("div", { class: "job-details" },
    el("div", { class: "details-head" },
      companyBadge(job),
      el("div", {},
        badges(job),
        el("h2", { id: "dialog-title" }, job.title),
        job.company ? el("p", { class: "company" }, job.company) : null,
        facts(job, { withDate: true, miles: match.distance_miles }),
        jobFactsLine(job, match.job_facts))),
    // Apply and Save first, so nobody has to scroll past the whole posting to find them
    el("div", { class: "details-actions details-actions-top" }, applyLink(job),
      actions ? actions(match) : null),
    job.status && job.status !== "active"
      ? alertBox("warning", "This job is no longer open.") : null,
    el("section", { class: `fit-box match-${label.tone}`, "aria-labelledby": "fit-title" },
      matchRing(match.score, label, "small"),
      el("div", {},
        el("h3", { id: "fit-title" }, label.text),
        match.explanation ? el("p", {}, match.explanation) : null,
        highlightList(match, 8))),
    el("section", { class: "details-section" },
      el("h3", {}, "Skills"),
      match.matched_skills.length
        ? [el("h4", {}, "In your resume"), chips(match.matched_skills, "chips-yes")] : null,
      missingCount
        ? [el("h4", {}, "Asked for, not found in your resume"), chips(match.missing_skills, "chips-no")]
        : null,
      match.missing_preferred_skills.length
        ? [el("h4", {}, "Nice to have, not found in your resume"),
          chips(match.missing_preferred_skills, "chips-no")]
        : null,
      !match.matched_skills.length && !missingCount && !match.missing_preferred_skills.length
        ? el("p", { class: "muted" }, "This posting does not list specific skills.") : null),
    match.requirement_checks && match.requirement_checks.length
      ? el("section", { class: "details-section" },
        el("h3", {}, "Requirements compared with your resume"),
        checksList(match.requirement_checks))
      : null,
    otherOpeningsSection(match),
    el("details", { class: "why" },
      el("summary", {}, "How this match was scored"),
      scoreParts(match)),
    job.description ? el("section", { class: "details-section" },
      el("h3", {}, "About the job"), preText(job.description)) : null,
    job.requirements ? el("section", { class: "details-section" },
      el("h3", {}, "What the posting asks for"), preText(job.requirements)) : null,
    job.is_synthetic
      ? alertBox("info", "This is a made-up sample posting used to test the service. It is "
        + "not a real job opening.")
      : null);
}

/** A posting on its own, without a match (for example a saved job). */
export function postingDetails(job, { extra, actions } = {}) {
  return el("div", { class: "job-details" },
    el("div", { class: "details-head" },
      companyBadge(job),
      el("div", {},
        badges(job),
        el("h2", { id: "dialog-title" }, job.title),
        job.company ? el("p", { class: "company" }, job.company) : null,
        facts(job, { withDate: true }))),
    el("div", { class: "details-actions details-actions-top" }, applyLink(job),
      actions ? actions(job) : null),
    job.status && job.status !== "active"
      ? alertBox("warning", "This job is no longer open.") : null,
    extra || null,
    job.description ? el("section", { class: "details-section" },
      el("h3", {}, "About the job"), preText(job.description)) : null,
    job.requirements ? el("section", { class: "details-section" },
      el("h3", {}, "What the posting asks for"), preText(job.requirements)) : null,
    job.is_synthetic
      ? alertBox("info", "This is a made-up sample posting used to test the service. It is "
        + "not a real job opening.")
      : null);
}

/** Posting text as headings, short paragraphs, and bullet lists; legal notes folded. */
function preText(text) {
  const { blocks, legal } = formatPosting(text);
  return el("div", { class: "posting-text" },
    blocks.map((block) => {
      if (block.type === "h") {
        return el(block.minor ? "h5" : "h4", { class: "posting-heading" }, block.text);
      }
      if (block.type === "ul") {
        return el("ul", { class: "posting-list" }, block.items.map((item) => el("li", {}, item)));
      }
      return el("p", {}, block.label ? [el("strong", {}, `${block.label}: `), block.text]
        : block.text);
    }),
    legal.length ? el("details", { class: "posting-legal" },
      el("summary", {}, "Legal notes"),
      legal.map((sentence) => el("p", {}, sentence))) : null);
}

export function occupationsList(occupations) {
  if (!occupations || !occupations.length) return null;
  return el("section", { class: "card side-card", "aria-labelledby": "occ-title" },
    el("h2", { id: "occ-title", class: "side-title" }, "Occupations that fit your resume"),
    el("ol", { class: "occupations" }, occupations.slice(0, 5).map((o) =>
      el("li", {}, el("span", {}, o.title), el("span", { class: "muted small" }, ` ${o.code}`)))),
    el("p", { class: "muted small" },
      "From the O*NET occupation catalog. These are kinds of work, not job openings."));
}

// -- the profile read from the resume, with editable skills -------------------------------

/**
 * A list of short items (skills, licenses) with remove buttons, an add box, and optional
 * one-click suggestions. Edits change holder[field] in place; onChange runs after each edit.
 */
export function chipEditor(holder, field, title, placeholder,
  { idPrefix = "p", onChange, suggestions = [], emptyText = "None found", limit = 500 } = {}) {
  const list = el("ul", { class: "chips chips-edit", "aria-label": title });
  const input = el("input", {
    type: "text", id: `${idPrefix}-${field}-add`, maxlength: "100", placeholder,
    autocomplete: "off",
  });
  const status = el("p", { class: "visually-hidden", "aria-live": "polite" });

  function render() {
    replace(list, holder[field].map((item, i) => el("li", { class: "chip" },
      el("span", {}, item),
      el("button", {
        type: "button", class: "chip-remove", "aria-label": `Remove ${item}`,
        onclick: () => {
          holder[field] = holder[field].filter((_, j) => j !== i);
          status.textContent = `Removed ${item}`;
          render();
          input.focus(); // the removed button is gone, so keep keyboard users in place
          onChange && onChange();
        },
      }, "×"))));
    if (!holder[field].length) list.appendChild(el("li", { class: "muted small" }, emptyText));
    paintSuggestions();
  }

  function add(value = input.value, { fromBox = true } = {}) {
    const before = holder[field].length;
    if (before >= limit) {
      status.textContent = `You can add up to ${limit}.`;
      return;
    }
    holder[field] = addUnique(holder[field], value);
    if (holder[field].length !== before) {
      status.textContent = `Added ${value.trim()}`;
      if (fromBox) input.value = "";
      render();
      onChange && onChange();
    }
  }

  // Suggestions not already in the list, as buttons that add them
  const suggestionList = el("div", { class: "suggestions" });
  function paintSuggestions() {
    const have = new Set(holder[field].map((item) => item.toLowerCase()));
    const left = suggestions.filter((item) => !have.has(item.toLowerCase()));
    replace(suggestionList, left.length ? [
      el("span", { class: "small muted" }, "Common: "),
      ...left.map((item) => el("button", {
        type: "button", class: "suggestion",
        onclick: () => {
          add(item, { fromBox: false });
          input.focus();
        },
      }, `+ ${item}`, el("span", { class: "visually-hidden" }, ` add to ${title.toLowerCase()}`))),
    ] : []);
  }

  // Enter in the add box adds the item instead of submitting a form
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      event.preventDefault();
      add();
    }
  });

  render();
  return el("div", { class: "profile-group" },
    el("h3", {}, title),
    list,
    el("div", { class: "add-row" },
      el("label", { class: "visually-hidden", for: `${idPrefix}-${field}-add` },
        `Add to ${title.toLowerCase()}`),
      input,
      el("button", {
        type: "button", class: "button button-small",
        onclick: () => add(),
      }, "Add")),
    suggestions.length ? suggestionList : null,
    status);
}


/**
 * Editable skills and certifications, plus the jobs and schools read from the resume.
 * Edits change `profile` in place; onChange runs after each edit.
 */
export function profileEditor(profile, { onChange, idPrefix = "p" } = {}) {
  const container = el("div", { class: "profile" });

  const jobs = (profile.experience || []).filter((e) => e.title || e.company);
  const schools = (profile.education || []).filter((e) => e.degree || e.institution);
  container.append(
    chipEditor(profile, "skills", "Skills", "Add a skill, e.g. Forklift", { idPrefix, onChange }),
    chipEditor(profile, "certifications", "Licenses and certifications", "Add one, e.g. CDL",
      { idPrefix, onChange }),
    el("div", { class: "profile-group" },
      el("h3", {}, "Work history"),
      jobs.length
        ? el("ul", { class: "plain-list" }, jobs.map((e) => el("li", {},
          el("strong", {}, e.title || "Job"),
          e.company ? ` at ${e.company}` : "",
          e.years !== null && e.years !== undefined
            ? el("span", { class: "muted small" }, ` (${yearsText(e.years)})`) : null)))
        : el("p", { class: "muted small" }, "None found")),
    el("div", { class: "profile-group" },
      el("h3", {}, "Education"),
      schools.length
        ? el("ul", { class: "plain-list" }, schools.map((e) => el("li", {},
          el("strong", {}, [e.degree, e.field].filter(Boolean).join(", ") || "Education"),
          e.institution ? ` at ${e.institution}` : "",
          e.in_progress
            ? el("span", { class: "muted small" },
              e.year ? ` (in progress, expected ${e.year})` : " (in progress)")
            : e.year ? el("span", { class: "muted small" }, ` (${e.year})`) : null)))
        : el("p", { class: "muted small" }, "None found")),
  );
  return container;
}

/** A copy of the profile that edits can change without touching the original. */
export function editableProfile(profile) {
  const copy = JSON.parse(JSON.stringify(profile || {}));
  copy.skills = copy.skills || [];
  copy.certifications = copy.certifications || [];
  copy.experience = copy.experience || [];
  copy.education = copy.education || [];
  copy.warnings = copy.warnings || [];
  return copy;
}

// -- the job list with its notice ---------------------------------------------------------

// The server returns jobs best match first; these only reorder the jobs already shown
const SORTS = {
  best: ["Best match", null],
  near: ["Nearest first", (a, b) => (a.distance_miles ?? Infinity) - (b.distance_miles ?? Infinity)],
  new: ["Newest first", (a, b) => (Date.parse(b.job.posted_at) || 0) - (Date.parse(a.job.posted_at) || 0)],
};
let sortChoice = "best";

export function resultsList(result, { onDetails, emptyText, actions } = {}) {
  const matches = result.matches || [];
  const hasDistance = matches.some((m) => m.distance_miles !== null && m.distance_miles !== undefined);
  if (sortChoice === "near" && !hasDistance) sortChoice = "best";
  const list = el("ol", { class: "job-list" });

  function paint() {
    const compare = SORTS[sortChoice][1];
    // Array sort is stable, so ties keep the best-match order
    const shown = compare ? [...matches].sort(compare) : matches;
    replace(list, shown.map((m, i) => el("li", {}, jobCard(m, i, { onDetails, actions }))));
  }

  let sorter = null;
  if (matches.length > 1) {
    const select = el("select", { id: "sort-jobs" },
      Object.entries(SORTS)
        .filter(([key]) => key !== "near" || hasDistance)
        .map(([key, [text]]) => el("option", { value: key, selected: key === sortChoice }, text)));
    select.addEventListener("change", () => {
      sortChoice = select.value;
      paint();
    });
    sorter = el("div", { class: "sort-row" },
      el("label", { for: "sort-jobs" }, "Sort these jobs"), select);
  }
  if (matches.length) paint();
  return el("div", { class: "results-list" },
    sorter,
    matches.length ? list
      : alertBox("info", emptyText || "No jobs matched. Try another city, or include remote jobs."),
    result.notice ? el("p", { class: "notice" }, result.notice) : null);
}
