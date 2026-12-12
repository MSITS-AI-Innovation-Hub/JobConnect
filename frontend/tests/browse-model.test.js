import assert from "node:assert/strict";
import { test } from "node:test";

import {
  browseQuery, experienceChoice, jobFactsList, jobFilterParams, PAGE_SIZE, resumeFactsText,
  snippet, summaryText, updatedText,
} from "../js/browse-model.js";

const all = { q: "", location: "", radius_miles: 25, include_remote: true, remote_only: false };

test("browseQuery sends only the page when nothing is chosen", () => {
  assert.equal(browseQuery(all), `offset=0&limit=${PAGE_SIZE}`);
});

test("browseQuery sends words, place, and distance", () => {
  const query = new URLSearchParams(browseQuery(
    { ...all, q: " nurse ", location: " Jackson ", radius_miles: 50 }, 40));
  assert.equal(query.get("q"), "nurse");
  assert.equal(query.get("location"), "Jackson");
  assert.equal(query.get("radius_miles"), "50");
  assert.equal(query.get("offset"), "40");
  assert.equal(query.has("include_remote"), false);
});

test("browseQuery leaves out the distance without a place, and for the town only", () => {
  assert.equal(new URLSearchParams(browseQuery({ ...all, radius_miles: 50 })).has("radius_miles"),
    false);
  const town = new URLSearchParams(browseQuery({ ...all, location: "Tupelo", radius_miles: null }));
  assert.equal(town.get("location"), "Tupelo");
  assert.equal(town.has("radius_miles"), false);
});

test("browseQuery with remote only ignores the place", () => {
  const query = new URLSearchParams(browseQuery(
    { ...all, location: "Jackson", remote_only: true, include_remote: false }));
  assert.equal(query.get("remote_only"), "true");
  assert.equal(query.has("location"), false);
  assert.equal(query.has("include_remote"), false);
});

test("browseQuery says when remote jobs are left out", () => {
  const query = new URLSearchParams(browseQuery(
    { ...all, location: "Jackson", include_remote: false }));
  assert.equal(query.get("include_remote"), "false");
});

test("summaryText describes the search", () => {
  assert.equal(summaryText(2962, all), "2,962 open jobs");
  assert.equal(summaryText(1, { ...all, q: "cook" }), "1 open job for \"cook\"");
  assert.equal(summaryText(40, { ...all, location: "Jackson", radius_miles: 25 }),
    "40 open jobs within 25 miles of Jackson");
  assert.equal(summaryText(3, { ...all, location: "Tupelo", radius_miles: null }),
    "3 open jobs in Tupelo");
  assert.equal(summaryText(5, { ...all, location: "Tupelo", remote_only: true }),
    "5 open jobs that are remote");
});

test("snippet flattens the text and cuts at a word", () => {
  assert.equal(snippet("  Line one.\n\nLine  two. "), "Line one. Line two.");
  assert.equal(snippet(null), "");
  const long = "word ".repeat(100);
  const short = snippet(long, 50);
  assert.ok(short.endsWith("..."));
  assert.ok(short.length <= 53);
  assert.ok(!short.includes("wor..."));
});

test("snippet drops Markdown marks some postings use", () => {
  assert.equal(snippet("**Overview** **Lead with care!** Are you a nurse?"),
    "Overview Lead with care! Are you a nurse?");
  assert.equal(snippet("## Duties\n- Stock shelves"), "Duties - Stock shelves");
});

test("browseQuery sends the job filters", () => {
  const query = new URLSearchParams(browseQuery({
    ...all, education: "bachelor", experience_years: "2",
    job_types: ["full_time", "internship"], stated_only: true,
  }));
  assert.equal(query.get("education"), "bachelor");
  assert.equal(query.get("experience_years"), "2");
  assert.equal(query.get("job_types"), "full_time,internship");
  assert.equal(query.get("stated_only"), "true");
});

test("jobFilterParams leaves out unset filters, and stated_only without a filter", () => {
  assert.deepEqual(jobFilterParams(all), {});
  assert.deepEqual(jobFilterParams({ ...all, education: "", job_types: [], stated_only: true }),
    {});
  assert.deepEqual(jobFilterParams({ ...all, job_types: ["part_time"] }),
    { job_types: ["part_time"] });
});

test("experienceChoice picks the range holding the years", () => {
  assert.equal(experienceChoice(null), "");
  assert.equal(experienceChoice(0.5), "2");
  assert.equal(experienceChoice(2), "2");
  assert.equal(experienceChoice(3.4), "5");
  assert.equal(experienceChoice(5.3), "5");
  assert.equal(experienceChoice(8), "9");
  assert.equal(experienceChoice(14), "60");
});

test("resumeFactsText names the education and years", () => {
  assert.equal(resumeFactsText("bachelor", 3.2),
    "a bachelor's degree and about 3 years of work");
  assert.equal(resumeFactsText("associate", 1), "an associate degree and about 1 year of work");
  assert.equal(resumeFactsText("high_school", null), "a high school diploma");
  assert.equal(resumeFactsText(null, 0.4), "under a year of work");
  assert.equal(resumeFactsText(null, null), "");
});

test("jobFactsList says what a posting asks for, or that it does not say", () => {
  assert.deepEqual(jobFactsList({
    education: "bachelor's degree", education_strict: false, experience_years: 3,
    job_types: ["full_time"],
  }), [["Education", "Bachelor's degree or equivalent experience"], ["Experience", "3+ years"],
    ["Job type", "Full-time"]]);
  assert.deepEqual(jobFactsList({ education: null, experience_years: null, job_types: [] }),
    [["Education", "Not stated"], ["Experience", "Not stated"], ["Job type", "Not stated"]]);
  assert.deepEqual(jobFactsList({ experience_years: 0.5, job_types: ["internship"] })[1],
    ["Experience", "6 months"]);
  assert.deepEqual(jobFactsList(null), []);
});

test("resumeFactsText names a degree in progress", () => {
  assert.equal(resumeFactsText("high_school", 1, "bachelor", 2028),
    "a bachelor's degree in progress (expected 2028) and about 1 year of work");
  assert.equal(resumeFactsText("high_school", null, "bachelor", null),
    "a bachelor's degree in progress");
});

test("jobFactsList shows a posting for current students", () => {
  assert.deepEqual(jobFactsList({
    education: null, student: "current master's or PhD student", job_types: ["internship"],
  })[0], ["Education", "Current master's or PhD student"]);
});

test("updatedText says when the listings were updated, or nothing without a date", () => {
  assert.equal(updatedText("Dec 3, 2026, 3:04 AM"),
    " Listings updated as of Dec 3, 2026, 3:04 AM.");
  assert.equal(updatedText(""), "");
});
