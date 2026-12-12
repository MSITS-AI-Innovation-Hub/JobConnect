// About JobConnect: how matching works, privacy, where the data comes from, and known limits.
// Every statement here should match the code and docs; check them when either changes.

import { el, replace } from "./dom.js";

export const ABOUT_ROUTE = "#/about";

function section(id, title, ...children) {
  return el("section", { class: "card about-section", "aria-labelledby": id },
    el("h2", { id }, title), ...children);
}

function list(items) {
  return el("ul", { class: "plain-list bullets" }, items.map((item) => el("li", {}, item)));
}

export function renderAbout(main) {
  replace(main,
    el("section", { class: "hero" },
      el("div", { class: "container container-narrow" },
        el("h1", { tabindex: "-1" }, "About JobConnect"),
        el("p", { class: "lead" }, "JobConnect lists open jobs in Mississippi that anyone can "
          + "browse, and suggests the ones that fit a person's resume, explaining each "
          + "suggestion in plain words."))),
    el("div", { class: "container container-narrow page about" },
      el("nav", { class: "about-toc", "aria-label": "On this page" },
        el("ul", {},
          [["about-how", "How matches are chosen"], ["about-meaning", "What a match means"],
            ["about-privacy", "Your privacy"], ["about-data", "Where the data comes from"],
            ["about-limits", "Known limits"], ["about-who", "Who made it"]]
            .map(([id, text]) => el("li", {}, el("a", {
              href: `#${id}`,
              onclick: (event) => {
                // Hash links would change the page; scroll to the section instead
                event.preventDefault();
                const target = document.getElementById(id);
                target.scrollIntoView();
                target.setAttribute("tabindex", "-1");
                target.focus({ preventScroll: true });
              },
            }, text))))),

      section("about-how", "How matches are chosen",
        el("ol", { class: "steps" },
          el("li", {}, el("strong", {}, "Reading the resume. "),
            "Skills, licenses and certificates, work history, and education are read from the "
            + "resume, or taken from the answers when someone builds a resume here. You can "
            + "check what was read and fix it."),
          el("li", {}, el("strong", {}, "Comparing with each open job. "),
            "Each job is compared by meaning (how close the resume and the posting are "
            + "overall), by skills (which of the job's skills the resume mentions), by "
            + "requirements (degree, years of experience, and licenses), by kind of work "
            + "(whether the job's occupation is one the resume fits, which only moves a job up), "
            + "and by title (how close the job title is to the roles in the resume). Meaning "
            + "counts most, then skills, then requirements and kind of work, then title. A posting "
            + "that names only one or two skills or requirements counts as weaker evidence, and "
            + "a job whose title is clearly above or below the "
            + "work experience in the resume (for example a director role for a student) is "
            + "moved down."),
          el("li", {}, el("strong", {}, "Showing why. "),
            "Each job shows the skills you have and the ones not found in your resume, and "
            + "checks each requirement. Kinds of work that fit the resume come from the O*NET "
            + "occupation catalog."))),

      section("about-meaning", "What a match means",
        el("p", {}, "Jobs are labeled Strong match, Good match, or Fair match. The label "
          + "compares your resume with the posting. It is not a prediction that you will be "
          + "hired, and no percentage is shown for that reason."),
        el("p", {}, "\"Not found in your resume\" means the resume does not mention it, not that "
          + "you lack it. If you have a skill or license that was missed, add it and update "
          + "your matches. Always read the full posting before you apply."),
        el("p", {}, "The education, experience, and job type filters hide jobs that ask for "
          + "more than you choose. They go by what the posting says, and most postings do not "
          + "say: those jobs are kept and marked \"Not stated\", so check the posting.")),

      section("about-privacy", "Your privacy",
        list([
          "Without signing in, your resume is read to find matches and then discarded. It is "
            + "not saved, and what was read from it stays in your browser tab only.",
          "If you sign in with Google, JobConnect keeps your name and email address from Google, "
            + "the resume you upload while signed in and what was read from it (sample resumes "
            + "are never kept), the jobs you save and your notes, and your weekly email "
            + "settings.",
          "You can download or delete your resume, or delete your whole account and everything "
            + "kept about it, at any time from My account.",
          "When the AI resume reader is used, email addresses and phone numbers are removed "
            + "from the text before it is sent to it. When the AI reader is not available, a "
            + "simpler reader runs on the JobConnect server instead.",
          "A scanned PDF is a picture, so it is sent to the AI reader as it is, with any email "
            + "address or phone number on it. To keep those out, upload the Word or Google "
            + "Docs file, or a PDF saved from it.",
          "In the resume builder, your answers are sent to the JobConnect server to make your "
            + "resume file and its preview. The server keeps nothing, unless you choose to save "
            + "the resume to your account. Your name, phone, email, and summary are not used "
            + "to find matches.",
          "Weekly job emails are off until you turn them on, and every email has an "
            + "unsubscribe link.",
          "The service's logs record outcomes and timings, not resume content, names, or email "
            + "addresses. There is no advertising or tracking on this site. The only outside "
            + "services the pages load are Google Fonts and, for sign-in, Google's sign-in "
            + "script.",
        ])),

      section("about-data", "Where the data comes from",
        list([
          "Job postings: the public job search of the Mississippi Department of Employment "
            + "Security (MDES). Once a day, JobConnect collects the postings from the last 30 "
            + "days across the state. \"View and apply\" opens the job on the MDES job site, "
            + "where you apply.",
          "Postings come from employers through MDES and the National Labor Exchange (NLx), "
            + "and from the State Personnel Board (state government jobs).",
          "Job locations: the city in the posting, or the Mississippi town nearest to the job's "
            + "map point.",
          "Occupations: O*NET OnLine from the U.S. Department of Labor (CC BY 4.0).",
          "Distances: map points for Mississippi cities, towns, and ZIP codes from the U.S. "
            + "Census Bureau.",
        ])),

      section("about-limits", "Known limits",
        list([
          "A job can close before the next daily update notices. Check on the MDES job site "
            + "that it is still open before you apply.",
          "Jobs are removed from JobConnect 45 days after they were posted.",
          "State government jobs often list little more than the title, pay, and location, so "
            + "there is less to compare with your resume.",
          "Resume reading can miss or misread things, especially in unusual layouts or "
            + "scanned PDFs. Scans are read only by the AI reader, and only their first four "
            + "pages. Check what was read and fix it.",
          "Distances are straight-line miles between town centers, not driving distance.",
          "The weekly email matches jobs by the town name in your settings, not by distance.",
          "Saved jobs and their status are your own notes. JobConnect does not apply for you "
            + "or tell employers anything.",
        ])),

      section("about-who", "Who made it",
        el("p", {}, "JobConnect is a prototype from the Mississippi State University AI Innovation "
          + "Hub, built to help Mississippi job seekers. It is not an official Mississippi "
          + "Department of Employment Security (MDES) website."),
        el("p", {}, el("a", { class: "button button-primary", href: "#/" }, "Find jobs")))));
}
