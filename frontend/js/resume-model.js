// The resume builder's answers, and what is made from them: the profile used for matching,
// and the draft the server turns into a formatted resume (PDF or Word). No page code here,
// so it can be tested with Node.

export const LIMITS = {
  text: 300, // the API's limit for one profile entry
  name: 120,
  summary: 1000,
  duties: 2000,
  dutyLines: 20,
  jobs: 10,
  projects: 10,
  projectLines: 10,
  awards: 10,
  skills: 60,
  certifications: 30,
};

export const EDUCATION_LEVELS = [
  ["", "Choose one"],
  ["none", "I did not finish high school"],
  ["high_school", "High school diploma or GED"],
  ["some_college", "Some college, no degree"],
  ["associate", "Associate degree"],
  ["bachelor", "Bachelor's degree"],
  ["master", "Master's degree"],
  ["doctorate", "Doctorate"],
];

// Degree names the matcher understands (see resume_degree_level in matching/requirements.py)
const DEGREE_NAMES = {
  high_school: "High school diploma",
  associate: "Associate degree",
  bachelor: "Bachelor's degree",
  master: "Master's degree",
  doctorate: "Doctorate",
};

export const SKILL_SUGGESTIONS = [
  "Customer service", "Cash handling", "Microsoft Office", "Data entry", "Scheduling",
  "Forklift", "Inventory", "Food safety", "Patient care", "Cleaning", "Driving",
  "Teamwork", "Training others", "Bilingual (Spanish)",
];

export const LICENSE_SUGGESTIONS = [
  "Driver's license", "CDL Class A", "CNA", "CPR", "ServSafe", "Forklift certification",
  "OSHA 10",
];

const OLDEST_YEAR = 1960;

/** Years for the From and To lists, newest first. */
export function yearChoices(now = new Date()) {
  const years = [];
  for (let year = now.getFullYear(); year >= OLDEST_YEAR; year -= 1) years.push(String(year));
  return years;
}

export function emptyJob() {
  return { title: "", company: "", start: "", end: "", duties: "" };
}

export function emptyProject() {
  return { name: "", year: "", link: "", details: "" };
}

export function emptyAward() {
  return { name: "", giver: "", year: "" };
}

export function emptyAnswers() {
  return {
    name: "", city: "", phone: "", email: "", summary: "",
    jobs: [emptyJob()],
    skills: [],
    certifications: [],
    education: { level: "", field: "", school: "", year: "" },
    // Optional sections: none until the person adds one
    projects: [],
    awards: [],
  };
}

export function cleanText(value, limit = LIMITS.text) {
  return String(value ?? "").replace(/\s+/g, " ").trim().slice(0, limit);
}

function dutyLines(value, limit = LIMITS.dutyLines) {
  // One thing per line; a typed bullet or dash at the start is dropped
  return String(value ?? "").split(/\r?\n/)
    .map((line) => line.replace(/^\s*[-*•]\s*/, "").replace(/\s+/g, " ").trim())
    .filter(Boolean).slice(0, limit);
}

function uniqueList(items, limit) {
  const seen = new Set();
  const result = [];
  for (const item of items || []) {
    const text = cleanText(item);
    if (!text || seen.has(text.toLowerCase())) continue;
    seen.add(text.toLowerCase());
    result.push(text);
  }
  return result.slice(0, limit);
}

/**
 * Years in a job from its From and To years, for matching. "present" counts to this year.
 * The same year counts as half a year. Null when a year is missing or To is before From.
 */
export function jobYears(job, now = new Date()) {
  const start = Number(job.start);
  if (!job.start || !Number.isFinite(start)) return null;
  const end = job.end === "present" ? now.getFullYear() : Number(job.end);
  if (!job.end || !Number.isFinite(end) || end < start) return null;
  return Math.max(0.5, end - start);
}

/** "2021 - Present", "2019 - 2021", "2019", or "". */
export function jobDates(job) {
  const end = job.end === "present" ? "Present" : job.end;
  if (job.start && end) return `${job.start} - ${end}`;
  return job.start || (end && end !== "Present" ? end : "");
}

function filledJobs(answers) {
  return (answers.jobs || [])
    .map((job) => ({
      title: cleanText(job.title),
      company: cleanText(job.company),
      start: job.start || "",
      end: job.end || "",
      duties: dutyLines(job.duties),
    }))
    .filter((job) => job.title || job.company || job.duties.length)
    .slice(0, LIMITS.jobs);
}

function educationEntries(education, { forMatching }) {
  const level = education && education.level;
  const field = cleanText(education && education.field) || null;
  const school = cleanText(education && education.school) || null;
  const year = Number(education && education.year) || null;
  if (!level || level === "none") return [];
  if (level === "some_college") {
    const entries = [{ degree: "Some college", field, institution: school, year }];
    // College admission needs a diploma or GED, so the matcher is told so too
    if (forMatching) {
      entries.push({ degree: DEGREE_NAMES.high_school, field: null, institution: null,
        year: null });
    }
    return entries;
  }
  if (level === "high_school") {
    return [{ degree: DEGREE_NAMES.high_school, field: null, institution: school, year }];
  }
  return [{ degree: DEGREE_NAMES[level], field, institution: school, year }];
}

/** The profile sent for matching. Name, phone, email, and the summary are never part of it. */
export function answersToProfile(answers, now = new Date()) {
  return {
    skills: uniqueList(answers.skills, LIMITS.skills),
    certifications: uniqueList(answers.certifications, LIMITS.certifications),
    experience: filledJobs(answers).map((job) => ({
      title: job.title || null,
      company: job.company || null,
      years: jobYears(job, now),
      description: job.duties.join("\n").slice(0, LIMITS.duties) || null,
    })),
    education: educationEntries(answers.education, { forMatching: true }),
    location: cleanText(answers.city) || null,
    warnings: [],
  };
}

function filledProjects(answers) {
  return (answers.projects || [])
    .map((project) => ({
      name: cleanText(project.name),
      year: project.year || "",
      link: cleanText(project.link),
      details: dutyLines(project.details, LIMITS.projectLines),
    }))
    .filter((project) => project.name)
    .slice(0, LIMITS.projects);
}

function filledAwards(answers) {
  return (answers.awards || [])
    .map((award) => ({
      name: cleanText(award.name), giver: cleanText(award.giver), year: award.year || "",
    }))
    .filter((award) => award.name)
    .slice(0, LIMITS.awards);
}

/** What the server needs to make the formatted resume (POST /resumes/build). */
export function answersToDraft(answers) {
  return {
    name: cleanText(answers.name, LIMITS.name),
    city: cleanText(answers.city),
    phone: cleanText(answers.phone, 60),
    email: cleanText(answers.email),
    summary: cleanText(answers.summary, LIMITS.summary),
    jobs: filledJobs(answers).map((job) => ({
      title: job.title, company: job.company, dates: jobDates(job), duties: job.duties,
    })),
    skills: uniqueList(answers.skills, LIMITS.skills),
    certifications: uniqueList(answers.certifications, LIMITS.certifications),
    education: educationEntries(answers.education, { forMatching: false }).map((entry) => ({
      degree: entry.degree || "", field: entry.field || "", school: entry.institution || "",
      year: entry.year ? String(entry.year) : "",
    })),
    projects: filledProjects(answers),
    awards: filledAwards(answers),
  };
}

/** Problems to fix first, as {field, message}. Empty when the answers are usable. */
export function checkAnswers(answers) {
  const problems = [];
  (answers.jobs || []).forEach((job, i) => {
    const started = cleanText(job.company) || dutyLines(job.duties).length || job.start
      || job.end;
    if (started && !cleanText(job.title)) {
      problems.push({ field: `job-${i}-title`, message: `Add a job title for job ${i + 1}.` });
    }
    if (job.start && job.end && job.end !== "present" && Number(job.end) < Number(job.start)) {
      problems.push({ field: `job-${i}-end`,
        message: `In job ${i + 1}, the To year is before the From year.` });
    }
  });
  (answers.projects || []).forEach((project, i) => {
    const started = cleanText(project.link) || dutyLines(project.details).length || project.year;
    if (started && !cleanText(project.name)) {
      problems.push({ field: `project-${i}-name`,
        message: `Add a name for project ${i + 1}, or remove it.` });
    }
  });
  (answers.awards || []).forEach((award, i) => {
    if ((cleanText(award.giver) || award.year) && !cleanText(award.name)) {
      problems.push({ field: `award-${i}-name`,
        message: `Add a name for award ${i + 1}, or remove it.` });
    }
  });
  const profile = answersToProfile(answers);
  const hasSomething = profile.experience.some((job) => job.title) || profile.skills.length
    || profile.certifications.length || profile.education.length;
  if (!hasSomething) {
    problems.push({ field: "job-0-title",
      message: "Add at least one job, skill, license, or your education, so there is "
        + "something to match." });
  }
  const email = cleanText(answers.email);
  if (email && !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email)) {
    problems.push({ field: "contact-email", message: "Check the email address." });
  }
  return problems;
}
