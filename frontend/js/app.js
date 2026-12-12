// JobConnect frontend: one Find jobs page (every open job, ranked for a resume when one is
// added), the resume builder, saved jobs, and (when the server has accounts on) an account
// that keeps a resume and sends a weekly email.

import { ACCOUNT_ROUTE, renderAccount, setupAccounts, updateNav } from "./account.js";
import { jobFilterParams } from "./browse-model.js";
import { jobDetails } from "./components.js";
import { el, replace } from "./dom.js";
import { ABOUT_ROUTE, renderAbout } from "./about.js";
import { BUILD_ROUTE, renderBuilder } from "./builder.js";
import { jobsState, renderJobs, useBuilderResult } from "./jobs.js";
import { HOME_ROUTE } from "./routes.js";
import { renderMyJobs, SAVED_ROUTE, saveButton } from "./saved.js";

const main = document.getElementById("main");
const config = window.JOBCONNECT_CONFIG || {};
const dialog = document.getElementById("job-dialog");
const dialogBody = document.getElementById("job-dialog-body");

// -- job details dialog -------------------------------------------------------------------

export function showJob(match) {
  showDialog(jobDetails(match, { actions: saveButton }));
}

function showDialog(content) {
  replace(dialogBody, content);
  dialogBody.scrollTop = 0;
  dialog.showModal();
  dialog.querySelector(".dialog-close").focus();
}

document.querySelector("#job-dialog .dialog-close").addEventListener("click", () => dialog.close());
dialog.addEventListener("click", (event) => {
  if (event.target === dialog) dialog.close(); // a click on the dimmed backdrop
});

// -- where-to-work fields (used by the resume builder) -------------------------------------

function filterFields(filters, idPrefix) {
  const city = el("input", {
    type: "text", id: `${idPrefix}-location`, name: "location", maxlength: "100",
    value: filters.location, placeholder: "e.g. Jackson or 39201", autocomplete: "off",
  });
  // An empty value means the town itself only (matched by name, as before distance search)
  const distance = el("select", { id: `${idPrefix}-distance`, name: "radius_miles" },
    [["", "That town only"], [10, "Within 10 miles"], [25, "Within 25 miles"],
      [50, "Within 50 miles"], [100, "Within 100 miles"]].map(([value, text]) =>
      el("option", { value, selected: String(value) === String(filters.radius_miles ?? "") },
        text)));
  const includeRemote = el("input", {
    type: "checkbox", id: `${idPrefix}-remote`, name: "include_remote",
    checked: filters.include_remote,
  });
  const remoteOnly = el("input", {
    type: "checkbox", id: `${idPrefix}-remote-only`, name: "remote_only",
    checked: filters.remote_only,
  });
  remoteOnly.addEventListener("change", () => {
    city.disabled = distance.disabled = includeRemote.disabled = remoteOnly.checked;
  });
  city.disabled = distance.disabled = includeRemote.disabled = filters.remote_only;

  function read() {
    return {
      location: city.value.trim(),
      radius_miles: distance.value ? Number(distance.value) : null,
      include_remote: includeRemote.checked,
      remote_only: remoteOnly.checked,
      max_results: 20,
      // The education, years, and job type filters chosen on Find jobs still apply
      ...jobFilterParams(filters),
    };
  }

  const fields = el("div", { class: "filters" },
    el("div", { class: "field" },
      el("label", { for: `${idPrefix}-location` }, "City or ZIP code (optional)"), city),
    el("div", { class: "field" },
      el("label", { for: `${idPrefix}-distance` }, "Distance"), distance),
    el("div", { class: "field field-checks" },
      el("div", { class: "check-row" }, includeRemote,
        el("label", { for: `${idPrefix}-remote` }, "Include remote jobs")),
      el("div", { class: "check-row" }, remoteOnly,
        el("label", { for: `${idPrefix}-remote-only` }, "Remote jobs only"))));
  return { fields, read };
}

window.addEventListener("jobconnect:preferences-saved", () => {
  jobsState.filtersFromSaved = false; // the next visit starts from the new email settings
});

// -- routing ------------------------------------------------------------------------------

// Bumped on every page change, so an answer that arrives late does not draw over a newer page
let pageId = 0;

function renderHome() {
  const id = pageId;
  renderJobs(main, { showDialog, showJob, isCurrent: () => id === pageId });
}

const routes = {
  [HOME_ROUTE]: renderHome,
  [BUILD_ROUTE]: () => renderBuilder(main, {
    filterFields,
    showDialog,
    filters: { ...jobsState.filters, max_results: 20 },
    onResults: (result, profile, filters) => {
      useBuilderResult(result, profile, filters);
      location.hash = HOME_ROUTE;
    },
  }),
  [SAVED_ROUTE]: () => renderMyJobs(main, { showDialog }),
  [ACCOUNT_ROUTE]: () => renderAccount(main),
  [ABOUT_ROUTE]: () => renderAbout(main),
};

// Older addresses: the upload, matches, and results pages are now part of Find jobs
const aliases = {
  "#/match": () => {},
  "#/results": () => {},
  "#/upload": () => { jobsState.focusResume = true; },
};

// The browser tab title for each page
const titles = {
  [HOME_ROUTE]: "Find jobs", [BUILD_ROUTE]: "Build a resume", [SAVED_ROUTE]: "My jobs",
  [ACCOUNT_ROUTE]: "My account", [ABOUT_ROUTE]: "About",
};

// Which menu item each page belongs to
const navFor = {
  [HOME_ROUTE]: HOME_ROUTE, [BUILD_ROUTE]: HOME_ROUTE, [SAVED_ROUTE]: SAVED_ROUTE,
  [ACCOUNT_ROUTE]: ACCOUNT_ROUTE, [ABOUT_ROUTE]: null,
};

function currentRoute() {
  return routes[location.hash] ? location.hash : HOME_ROUTE;
}

function route() {
  if (aliases[location.hash]) {
    aliases[location.hash]();
    location.replace(HOME_ROUTE); // fires hashchange, which draws Find jobs
    return;
  }
  pageId += 1;
  const hash = currentRoute();
  if (dialog.open) dialog.close();
  document.title = `${titles[hash]} - JobConnect`;
  updateNav(); // a session can end or start while the page stays open
  routes[hash]();
  for (const link of document.querySelectorAll(".nav a")) {
    if (link.getAttribute("href") === navFor[hash]) {
      link.setAttribute("aria-current", "page");
    } else {
      link.removeAttribute("aria-current");
    }
  }
  const heading = main.querySelector("h1");
  if (heading) heading.focus({ preventScroll: false });
  window.scrollTo(0, 0);
}

// The skip link must not change the hash, which would change the page
document.querySelector(".skip-link").addEventListener("click", (event) => {
  event.preventDefault();
  main.focus();
});

window.addEventListener("hashchange", route);
window.addEventListener("jobconnect:signed-out", () => {
  const hash = currentRoute();
  // Find jobs works signed out, so it is drawn again without the saved resume; the account
  // and My jobs pages need a session and show sign-in, with the "session ended" note
  if (hash === HOME_ROUTE || hash === ACCOUNT_ROUTE) route();
  else if (hash === SAVED_ROUTE) location.hash = ACCOUNT_ROUTE;
});

const notice = document.getElementById("demo-notice");
if (config.demoNotice) {
  notice.textContent = config.demoNotice;
  notice.hidden = false;
}

setupAccounts();
route();
