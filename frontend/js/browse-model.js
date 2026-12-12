// Browse page helpers with no page or network access, so they can be tested in Node.

import { stripMarkdown } from "./format.js";

export const PAGE_SIZE = 20;
const SNIPPET_CHARS = 220;

// -- job filters (what a person qualifies for and wants) -----------------------------------

export const EDUCATION_CHOICES = [
  // A degree not finished yet counts as the one before it, so a college student picks this
  ["", "Any"], ["high_school", "High school, GED, or in college"],
  ["associate", "Associate degree"],
  ["bachelor", "Bachelor's degree"], ["master", "Master's degree"], ["doctorate", "Doctorate"],
];
// The value is the most years a job may ask for; 10 or more hides nothing for years
export const EXPERIENCE_CHOICES = [
  ["", "Any"], ["2", "0 to 2 years"], ["5", "3 to 5 years"], ["9", "6 to 9 years"],
  ["60", "10 or more years"],
];
export const JOB_TYPE_CHOICES = [
  ["full_time", "Full-time"], ["part_time", "Part-time"], ["internship", "Internship"],
];

/** The job filter values for the API, with unset ones left out. */
export function jobFilterParams(chosen) {
  const params = {};
  if (chosen.education) params.education = chosen.education;
  if (chosen.experience_years) params.experience_years = Number(chosen.experience_years);
  const types = (chosen.job_types || []).filter(Boolean);
  if (types.length) params.job_types = types;
  if (params.education || params.experience_years !== undefined || types.length) {
    if (chosen.stated_only) params.stated_only = true;
  }
  return params;
}

/** The experience choice ("2", "5", ...) that holds this many years of work. */
export function experienceChoice(years) {
  if (years === null || years === undefined) return "";
  years = Math.round(years); // as the offer says it: 5.3 years is "about 5"
  if (years <= 2) return "2";
  if (years <= 5) return "5";
  if (years <= 9) return "9";
  return "60";
}

const EDUCATION_IN_SENTENCE = {
  high_school: "a high school diploma", associate: "an associate degree",
  bachelor: "a bachelor's degree", master: "a master's degree", doctorate: "a doctorate",
};

/**
 * "a bachelor's degree and about 3 years of work", for offering the resume's values. A
 * degree still in progress is named as such: "a bachelor's degree in progress (expected 2028)".
 */
export function resumeFactsText(education, years, studying = null, studyingYear = null) {
  const parts = [];
  if (studying && EDUCATION_IN_SENTENCE[studying]) {
    parts.push(`${EDUCATION_IN_SENTENCE[studying]} in progress`
      + (studyingYear ? ` (expected ${studyingYear})` : ""));
  } else if (EDUCATION_IN_SENTENCE[education]) {
    parts.push(EDUCATION_IN_SENTENCE[education]);
  }
  if (years !== null && years !== undefined) {
    const rounded = Math.round(years);
    parts.push(rounded < 1 ? "under a year of work"
      : `about ${rounded} ${rounded === 1 ? "year" : "years"} of work`);
  }
  return parts.join(" and ");
}

const TYPE_LABELS = { full_time: "Full-time", part_time: "Part-time", internship: "Internship" };

/** [label, value] pairs for what a posting asks for; "Not stated" where it does not say. */
export function jobFactsList(facts) {
  if (!facts) return [];
  const capital = (text) => text.charAt(0).toUpperCase() + text.slice(1);
  // A posting for current students says so ("Current master's or PhD student")
  const education = facts.student ? capital(facts.student)
    : facts.education
      ? capital(facts.education)
        + (facts.education_strict === false ? " or equivalent experience" : "")
      : "Not stated";
  const years = facts.experience_years;
  const experience = years === null || years === undefined ? "Not stated"
    : years < 1 ? `${Math.round(years * 12)} months`
      : `${Number.isInteger(years) ? years : years.toFixed(1)}+ ${years === 1 ? "year" : "years"}`;
  const types = (facts.job_types || []).map((type) => TYPE_LABELS[type] || type);
  return [["Education", education], ["Experience", experience],
    ["Job type", types.length ? types.join(", ") : "Not stated"]];
}

/** The query string for one page of results (empty fields are left out). */
export function browseQuery(chosen, offset = 0, limit = PAGE_SIZE) {
  const query = new URLSearchParams();
  const q = (chosen.q || "").trim();
  const location = (chosen.location || "").trim();
  if (q) query.set("q", q);
  if (chosen.remote_only) {
    query.set("remote_only", "true");
  } else {
    if (location) query.set("location", location);
    if (location && chosen.radius_miles) query.set("radius_miles", String(chosen.radius_miles));
    if (!chosen.include_remote) query.set("include_remote", "false");
  }
  const filters = jobFilterParams(chosen);
  for (const [key, value] of Object.entries(filters)) {
    query.set(key, Array.isArray(value) ? value.join(",") : String(value));
  }
  query.set("offset", String(offset));
  query.set("limit", String(limit));
  return query.toString();
}

/** " Listings updated as of Dec 3, 2026, 3:04 AM." after the summary, or "" without a date */
export function updatedText(when) {
  return when ? ` Listings updated as of ${when}.` : "";
}

/** "1,181 open jobs for "nurse" within 25 miles of Jackson" */
export function summaryText(total, chosen) {
  const count = `${total.toLocaleString("en-US")} open ${total === 1 ? "job" : "jobs"}`;
  const q = (chosen.q || "").trim();
  const location = (chosen.location || "").trim();
  let where = "";
  if (chosen.remote_only) where = " that are remote";
  else if (location && chosen.radius_miles) where = ` within ${chosen.radius_miles} miles of ${location}`;
  else if (location) where = ` in ${location}`;
  return `${count}${q ? ` for "${q}"` : ""}${where}`;
}

/** The start of the description as one line, for the card. */
export function snippet(text, limit = SNIPPET_CHARS) {
  const flat = stripMarkdown(text).replace(/\s+/g, " ").trim();
  if (flat.length <= limit) return flat;
  const cut = flat.slice(0, limit);
  const space = cut.lastIndexOf(" ");
  return `${(space > limit * 0.6 ? cut.slice(0, space) : cut).replace(/[\s.,;:]+$/, "")}...`;
}
