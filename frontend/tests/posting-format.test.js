import assert from "node:assert/strict";
import { test } from "node:test";

import { formatPosting } from "../js/posting-format.js";

// Invented postings in the shapes the job feed uses
const BOLD_AND_PLUS = "**About the role** As an Example Analyst, you will build reports. "
  + "You will work with a small team. **In this role, you will:** + Build dashboards. "
  + "+ Clean data. + Present results. **Work model** This is a hybrid role. "
  + "**What you need** + Python experience. + SQL experience. "
  + "**Benefits** Example Co offers the following: Health insurance + Paid time off "
  + "+ Retirement plan Disclaimer: The pay information is accurate as of the date of this "
  + "posting. Example Co is an equal opportunity employer.";

function headings(result) {
  return result.blocks.filter((b) => b.type === "h").map((b) => b.text);
}

function lists(result) {
  return result.blocks.filter((b) => b.type === "ul").map((b) => b.items);
}

test("bold headings and plus bullets become headings and lists", () => {
  const result = formatPosting(BOLD_AND_PLUS);
  assert.deepEqual(headings(result),
    ["About the role", "In this role, you will:", "Work model", "What you need", "Benefits"]);
  assert.deepEqual(lists(result), [
    ["Build dashboards.", "Clean data.", "Present results."],
    ["Python experience.", "SQL experience."],
    ["Health insurance", "Paid time off", "Retirement plan"],
  ]);
});

test("legal text is set apart, including a disclaimer inside the last bullet", () => {
  const result = formatPosting(BOLD_AND_PLUS);
  assert.deepEqual(result.legal, [
    "The pay information is accurate as of the date of this posting.",
    "Example Co is an equal opportunity employer.",
  ]);
  const text = JSON.stringify(result.blocks);
  assert.ok(!text.includes("equal opportunity"));
  assert.ok(!text.includes("Disclaimer"));
});

test("a plain label and a short phrase before a list", () => {
  const result = formatPosting("Job Summary: The clerk helps customers. Duties and Functions "
    + "+ Greet customers. + Stock shelves. Qualifications + Friendly manner. + Can lift 25 pounds.");
  assert.deepEqual(result.blocks[0],
    { type: "p", label: "Job Summary", text: "The clerk helps customers." });
  assert.deepEqual(headings(result), ["Duties and Functions", "Qualifications"]);
  assert.deepEqual(lists(result),
    [["Greet customers.", "Stock shelves."], ["Friendly manner.", "Can lift 25 pounds."]]);
});

test("lines with dashes, headings ending in dots, and label lines", () => {
  const result = formatPosting("Position Summary...\nKeep the store tidy.\n"
    + "You will shine if:\n- You like people\n- You stay organized\n"
    + "Time Type:\nFull time\nPay: $15 an hour");
  assert.deepEqual(headings(result), ["Position Summary", "You will shine if:"]);
  assert.deepEqual(lists(result), [["You like people", "You stay organized"]]);
  const labeled = result.blocks.filter((b) => b.label).map((b) => [b.label, b.text]);
  assert.deepEqual(labeled, [["Time Type", "Full time"], ["Pay", "$15 an hour"]]);
});

test("bold labels with short values stay on one line", () => {
  const result = formatPosting("Details below. **Shift:** Days **Travel:** Up to 10%");
  const labeled = result.blocks.filter((b) => b.label).map((b) => [b.label, b.text]);
  assert.deepEqual(labeled, [["Shift", "Days"], ["Travel", "Up to 10%"]]);
});

test("bold inside a sentence is not a heading", () => {
  const result = formatPosting("You will lead **example platform** work, with **remote options "
    + "for applicants in the region** , and more.");
  assert.deepEqual(headings(result), []);
  assert.equal(result.blocks.length, 1);
  assert.ok(result.blocks[0].text.includes("example platform work"));
  assert.deepEqual(result.legal, []);
});

test("short lines in a row are a heading and a list", () => {
  const result = formatPosting("Great team.\nBenefits\nHealth insurance\nDental\nVision");
  assert.deepEqual(headings(result), ["Benefits"]);
  assert.deepEqual(lists(result), [["Health insurance", "Dental", "Vision"]]);
});

test("numbers and plus signs inside words are not bullets", () => {
  const result = formatPosting("Requires 5+ years of C++ and a 401(k) plan.");
  assert.deepEqual(lists(result), []);
  assert.equal(result.blocks[0].text, "Requires 5+ years of C++ and a 401(k) plan.");
});

test("long paragraphs are split into a few sentences each", () => {
  const sentence = "This sentence describes the example job in some detail for testing.";
  const result = formatPosting(Array(9).fill(sentence).join(" "));
  assert.equal(result.blocks.length, 3);
  assert.ok(result.blocks.every((b) => b.type === "p"));
});

test("the requirements text JobConnect builds keeps its labels", () => {
  const result = formatPosting("Required: Associate degree in nursing\nOccupation: Registered "
    + "Nurses\nPay: $24.00 to $31.00 per hour\nDriver's license required.");
  assert.deepEqual(result.blocks.map((b) => b.label || null),
    ["Required", "Occupation", "Pay", null]);
});

test("empty text", () => {
  assert.deepEqual(formatPosting(""), { blocks: [], legal: [] });
  assert.deepEqual(formatPosting(null), { blocks: [], legal: [] });
});
