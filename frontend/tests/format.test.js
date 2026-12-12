import assert from "node:assert/strict";
import { test } from "node:test";

import {
  addUnique,
  capitalize,
  checkFile,
  checkStatus,
  errorFromResponse,
  fileType,
  initials,
  milesAway,
  matchLabel,
  partLabel,
  postedAgo,
  safeUrl,
  yearsText,
} from "../js/format.js";

test("match labels use the weekly email thresholds, never a percentage", () => {
  assert.equal(matchLabel(0.9).text, "Strong match");
  assert.equal(matchLabel(0.75).text, "Strong match");
  assert.equal(matchLabel(0.6).text, "Good match");
  assert.equal(matchLabel(0.59).text, "Fair match");
  for (const score of [0, 0.33, 0.8, 1]) assert.ok(!matchLabel(score).text.includes("%"));
});

test("score parts with nothing to compare say so", () => {
  assert.equal(partLabel(null), "Nothing to compare");
  assert.equal(partLabel(0.8), "High");
  assert.equal(partLabel(0.5), "Medium");
  assert.equal(partLabel(0.1), "Low");
});

test("not_found is worded as not in the resume, not as missing", () => {
  assert.equal(checkStatus("not_found").text, "Not found in your resume");
  assert.equal(checkStatus("met").text, "Meets it");
});

test("only http and https links are used", () => {
  assert.equal(safeUrl("https://jobs.example.org/1"), "https://jobs.example.org/1");
  assert.equal(safeUrl("http://jobs.example.org/1"), "http://jobs.example.org/1");
  assert.equal(safeUrl("javascript:alert(1)"), null);
  assert.equal(safeUrl("data:text/html,hi"), null);
  assert.equal(safeUrl("not a url"), null);
  assert.equal(safeUrl(null), null);
});

test("file checks match the server's limits", () => {
  const file = (name, size) => ({ name, size });
  assert.equal(checkFile(file("resume.PDF", 1000)), null);
  assert.equal(checkFile(file("resume.docx", 1000)), null);
  assert.match(checkFile(file("resume.doc", 1000)), /\.doc files/);
  assert.match(checkFile(file("resume.png", 1000)), /PDF, Word/);
  assert.match(checkFile(file("resume.txt", 0)), /empty/);
  assert.match(checkFile(file("resume.pdf", 6 * 1024 * 1024)), /5 MB/);
  assert.match(checkFile(null), /Choose/);
  assert.equal(fileType("my.resume.Txt"), "txt");
});

test("every API error shape becomes one message", () => {
  const coded = errorFromResponse(415, {
    detail: { code: "content_mismatch", message: "The file content does not look like a .pdf file." },
  });
  assert.deepEqual(coded, {
    status: 415, code: "content_mismatch",
    message: "The file content does not look like a .pdf file.",
  });

  const fields = errorFromResponse(422, {
    detail: [{ loc: ["body", "profile"], msg: "Value error, skills has more than 500 entries" }],
  });
  assert.equal(fields.code, "invalid_request");
  assert.match(fields.message, /profile/);
  assert.match(fields.message, /500 entries/);

  assert.equal(errorFromResponse(502, null).code, "service_unavailable");
  assert.equal(errorFromResponse(500, null).code, "error");
});

test("adding a skill ignores blanks and repeats in any case", () => {
  assert.deepEqual(addUnique(["Python"], "  sql "), ["Python", "sql"]);
  assert.deepEqual(addUnique(["Python"], "PYTHON"), ["Python"]);
  assert.deepEqual(addUnique(["Python"], "   "), ["Python"]);
  assert.deepEqual(addUnique([], "x".repeat(301)), []);
});

test("job lengths read naturally", () => {
  assert.equal(yearsText(0.5), "6 months");
  assert.equal(yearsText(1), "1 year");
  assert.equal(yearsText(4.4), "4.4 years");
  assert.equal(yearsText(null), "");
});

test("posting dates read as how long ago", () => {
  const now = new Date("2026-11-16T12:00:00Z");
  assert.equal(postedAgo("2026-11-16T08:00:00Z", now), "Posted today");
  assert.equal(postedAgo("2026-11-15T08:00:00Z", now), "Posted yesterday");
  assert.equal(postedAgo("2026-11-05T09:00:00Z", now), "Posted 11 days ago");
  assert.equal(postedAgo("2026-10-20T09:00:00Z", now), "Posted 3 weeks ago");
  assert.match(postedAgo("2026-08-01T09:00:00Z", now), /^Posted Aug \d+, 2026$/);
  assert.equal(postedAgo(null, now), "");
  assert.equal(postedAgo("not a date", now), "");
});

test("company badges use up to two letters", () => {
  assert.equal(initials("Pine Belt Example Hospital"), "PB");
  assert.equal(initials("Siemens"), "SI");
  assert.equal(initials("A&B Logistics"), "AB");
  assert.equal(initials(""), "?");
  assert.equal(capitalize("bachelor's degree"), "Bachelor's degree");
});

test("distances read in whole miles", () => {
  assert.equal(milesAway(13.2), "13 miles away");
  assert.equal(milesAway(0.6), "1 mile away");
  assert.equal(milesAway(0.2), "");
  assert.equal(milesAway(0), "");
  assert.equal(milesAway(null), "");
  assert.equal(milesAway(undefined), "");
});

test("stripMarkdown keeps the words and drops bold and heading marks", async () => {
  const { stripMarkdown } = await import("../js/format.js");
  assert.equal(stripMarkdown("**Overview**\n\n__Pay__: $15"), "Overview\n\nPay: $15");
  assert.equal(stripMarkdown("# Title\n  ## Sub\nNo #hashtag change"),
    "Title\nSub\nNo #hashtag change");
  assert.equal(stripMarkdown("2 * 3 = 6"), "2 * 3 = 6");
  assert.equal(stripMarkdown("Unclosed **bold"), "Unclosed bold");
  assert.equal(stripMarkdown(null), "");
});

test("levelWord names a level that lowered the score", async () => {
  const { levelWord } = await import("../js/format.js");
  assert.equal(levelWord({ job_level: "leadership", level_fit: 0.6 }), "Above your experience");
  assert.equal(levelWord({ job_level: "senior", level_fit: 0.85 }), "Above your experience");
  assert.equal(levelWord({ job_level: "internship", level_fit: 0.75 }), "Below your experience");
  assert.equal(levelWord({ job_level: "internship", level_fit: 1 }), null);
  assert.equal(levelWord({}), null);
});
