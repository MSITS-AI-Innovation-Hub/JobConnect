import assert from "node:assert/strict";
import { test } from "node:test";

import {
  answersToDraft,
  answersToProfile,
  checkAnswers,
  emptyAnswers,
  emptyAward,
  emptyProject,
  jobDates,
  jobYears,
  LIMITS,
  yearChoices,
} from "../js/resume-model.js";

const NOW = new Date("2026-11-16T12:00:00Z");

function sample() {
  const answers = emptyAnswers();
  answers.name = "Jordan Example";
  answers.city = "Jackson";
  answers.phone = "601-555-0100";
  answers.email = "jordan@example.com";
  answers.summary = "Friendly cashier who likes helping people.";
  answers.jobs = [
    { title: "Cashier", company: "Example Market", start: "2023", end: "present",
      duties: "Handled cash\n\n- Helped customers  " },
    { title: "", company: "", start: "", end: "", duties: "" },
  ];
  answers.skills = ["Customer service", "customer service", " Cash handling "];
  answers.certifications = ["ServSafe"];
  answers.education = { level: "high_school", field: "", school: "Example High School",
    year: "2022" };
  return answers;
}

test("job years come from the From and To years", () => {
  assert.equal(jobYears({ start: "2023", end: "present" }, NOW), 3);
  assert.equal(jobYears({ start: "2019", end: "2021" }, NOW), 2);
  assert.equal(jobYears({ start: "2021", end: "2021" }, NOW), 0.5);
  assert.equal(jobYears({ start: "2021", end: "" }, NOW), null);
  assert.equal(jobYears({ start: "", end: "2021" }, NOW), null);
  assert.equal(jobYears({ start: "2022", end: "2020" }, NOW), null);
});

test("job dates read like a resume", () => {
  assert.equal(jobDates({ start: "2021", end: "present" }), "2021 - Present");
  assert.equal(jobDates({ start: "2019", end: "2021" }), "2019 - 2021");
  assert.equal(jobDates({ start: "2019", end: "" }), "2019");
  assert.equal(jobDates({ start: "", end: "2021" }), "2021");
  assert.equal(jobDates({ start: "", end: "present" }), "");
});

test("the year lists run from this year back", () => {
  const years = yearChoices(NOW);
  assert.equal(years[0], "2026");
  assert.equal(years.at(-1), "1960");
});

test("answers become a profile without contact details or summary", () => {
  const profile = answersToProfile(sample(), NOW);
  assert.deepEqual(profile.skills, ["Customer service", "Cash handling"]);
  assert.deepEqual(profile.certifications, ["ServSafe"]);
  assert.equal(profile.experience.length, 1);
  assert.deepEqual(profile.experience[0], {
    title: "Cashier", company: "Example Market", years: 3,
    description: "Handled cash\nHelped customers",
  });
  assert.equal(profile.education[0].degree, "High school diploma");
  assert.equal(profile.education[0].year, 2022);
  assert.equal(profile.location, "Jackson");
  const text = JSON.stringify(profile);
  for (const secret of ["601-555-0100", "jordan@example.com", "Jordan Example", "likes helping"]) {
    assert.ok(!text.includes(secret), secret);
  }
});

test("education levels use degree names the matcher knows", () => {
  const answers = emptyAnswers();
  const degree = (level) => {
    answers.education = { level, field: "Nursing", school: "", year: "" };
    return answersToProfile(answers).education.map((e) => e.degree);
  };
  assert.deepEqual(degree("none"), []);
  assert.deepEqual(degree(""), []);
  assert.deepEqual(degree("associate"), ["Associate degree"]);
  assert.deepEqual(degree("bachelor"), ["Bachelor's degree"]);
  assert.deepEqual(degree("master"), ["Master's degree"]);
  assert.deepEqual(degree("doctorate"), ["Doctorate"]);
  assert.deepEqual(degree("some_college"), ["Some college", "High school diploma"]);
});

test("the draft for the formatted resume", () => {
  const draft = answersToDraft(sample());
  assert.equal(draft.name, "Jordan Example");
  assert.equal(draft.summary, "Friendly cashier who likes helping people.");
  assert.deepEqual(draft.jobs, [{ title: "Cashier", company: "Example Market",
    dates: "2023 - Present", duties: ["Handled cash", "Helped customers"] }]);
  assert.deepEqual(draft.skills, ["Customer service", "Cash handling"]);
  assert.deepEqual(draft.education, [{ degree: "High school diploma", field: "",
    school: "Example High School", year: "2022" }]);

  const college = emptyAnswers();
  college.education = { level: "some_college", field: "Business", school: "Example College",
    year: "" };
  // Only what was chosen is shown on the resume
  assert.deepEqual(answersToDraft(college).education, [{ degree: "Some college",
    field: "Business", school: "Example College", year: "" }]);
});

test("entries are cut to the API limits", () => {
  const answers = emptyAnswers();
  answers.jobs = Array.from({ length: 15 }, (_, i) => ({
    title: `Job ${i} ${"x".repeat(400)}`, company: "", start: "", end: "",
    duties: Array.from({ length: 30 }, (__, n) => `Task ${n} ${"y".repeat(200)}`).join("\n"),
  }));
  answers.skills = Array.from({ length: 80 }, (_, i) => `Skill ${i}`);
  answers.name = "n".repeat(200);
  const profile = answersToProfile(answers);
  assert.equal(profile.experience.length, LIMITS.jobs);
  assert.ok(profile.experience.every((e) => e.title.length <= 300));
  assert.ok(profile.experience.every((e) => e.description.length <= LIMITS.duties));
  assert.equal(profile.skills.length, LIMITS.skills);
  const draft = answersToDraft(answers);
  assert.equal(draft.name.length, LIMITS.name);
  assert.ok(draft.jobs.every((j) => j.duties.length <= LIMITS.dutyLines));
});

test("answers are checked first", () => {
  assert.equal(checkAnswers(sample()).length, 0);
  const empty = checkAnswers(emptyAnswers());
  assert.equal(empty.length, 1);
  assert.match(empty[0].message, /at least one/);

  const noTitle = emptyAnswers();
  noTitle.jobs = [{ title: "", company: "Example Market", start: "2020", end: "", duties: "" }];
  noTitle.skills = ["Driving"];
  assert.deepEqual(checkAnswers(noTitle).map((p) => p.field), ["job-0-title"]);

  const backwards = sample();
  backwards.jobs[0] = { ...backwards.jobs[0], start: "2022", end: "2020" };
  assert.deepEqual(checkAnswers(backwards).map((p) => p.field), ["job-0-end"]);

  const badEmail = sample();
  badEmail.email = "not an email";
  assert.deepEqual(checkAnswers(badEmail).map((p) => p.field), ["contact-email"]);

  const onlySkill = emptyAnswers();
  onlySkill.skills = ["Forklift"];
  assert.equal(checkAnswers(onlySkill).length, 0);
});

test("projects and awards are optional and go only on the resume", () => {
  const answers = sample();
  assert.deepEqual(answersToDraft(answers).projects, []);
  assert.deepEqual(answersToDraft(answers).awards, []);

  answers.projects = [
    { name: "Store layout refresh", year: "2024", link: "example.com/layout",
      details: "- Planned a new layout\nCut checkout lines" },
    emptyProject(),
  ];
  answers.awards = [{ name: "Employee of the Month", giver: "Example Market", year: "2023" },
    emptyAward()];
  const draft = answersToDraft(answers);
  assert.deepEqual(draft.projects, [{ name: "Store layout refresh", year: "2024",
    link: "example.com/layout", details: ["Planned a new layout", "Cut checkout lines"] }]);
  assert.deepEqual(draft.awards, [{ name: "Employee of the Month", giver: "Example Market",
    year: "2023" }]);
  // Not used for matching
  const profile = JSON.stringify(answersToProfile(answers));
  assert.ok(!profile.includes("Store layout") && !profile.includes("Employee of the Month"));
  assert.equal(checkAnswers(answers).length, 0);
});

test("a project or award needs a name", () => {
  const answers = sample();
  answers.projects = [{ name: "", year: "2024", link: "", details: "" }];
  answers.awards = [{ name: "", giver: "Example Market", year: "" }];
  assert.deepEqual(checkAnswers(answers).map((p) => p.field), ["project-0-name", "award-0-name"]);
});
