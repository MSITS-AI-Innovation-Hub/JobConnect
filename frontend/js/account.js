// Sign-in with Google and the "My account" page. Shown only when the server has accounts
// on (GET /me answers 401 or 200 instead of 404 accounts_disabled).
//
// My account holds the saved resume, the weekly email, and account settings. It never lists
// jobs: matches for the saved resume are on the Find jobs page.

import { api, ApiError, clearSession, getSession, setSession } from "./api.js";
import { alertBox, editableProfile, profileEditor } from "./components.js";
import { el, replace } from "./dom.js";
import { checkFile, formatDateTime, formatSize, MAX_FILE_MB } from "./format.js";
import { MATCH_ROUTE } from "./routes.js";

const config = window.JOBCONNECT_CONFIG || {};
const GOOGLE_SCRIPT = "https://accounts.google.com/gsi/client";
export const ACCOUNT_ROUTE = "#/account";

// null until the server has answered
export const accounts = { enabled: null };
let googleReady = null;
let rerender = () => {};

function onAccountPage() {
  return location.hash === ACCOUNT_ROUTE;
}

/** Shows a page, or repaints it when it is already showing. */
export function goTo(hash) {
  if (location.hash === hash) window.dispatchEvent(new HashChangeEvent("hashchange"));
  else location.hash = hash;
}

/** After a page fills in later, put focus back on its heading if it was lost. */
export function focusHeading(container) {
  const active = document.activeElement;
  if (active && active !== document.body && active.isConnected) return;
  const heading = container.querySelector("h1");
  if (heading) heading.focus({ preventScroll: true });
}

// -- the signed-in user, fetched once and shared by both pages ------------------------------

let mePromise = null;

/** GET /me, reused until something changes it. */
export function loadMe() {
  if (!mePromise) {
    mePromise = api.me().catch((error) => {
      mePromise = null;
      throw error;
    });
  }
  return mePromise;
}

export function forgetMe() {
  mePromise = null;
}

// -- navigation -------------------------------------------------------------------------

export function updateNav() {
  const link = document.getElementById("nav-account");
  const signedIn = Boolean(getSession());
  link.hidden = !(accounts.enabled && (signedIn || config.googleClientId));
  link.textContent = signedIn ? "My account" : "Sign in";
  document.getElementById("nav-saved").hidden = !(accounts.enabled && signedIn);
}

/** Show the sign-in page with a note saying why. */
export function askToSignIn(note) {
  pendingNote = note;
  goTo(ACCOUNT_ROUTE);
}

export function setupAccounts() {
  updateNav();
  api.accountsProbe()
    .then(() => { accounts.enabled = true; })
    .catch((error) => {
      // Only the server saying so turns accounts off; a network blip leaves them on
      accounts.enabled = !(error.status === 404 && error.code === "accounts_disabled");
    })
    .finally(() => {
      updateNav();
      rerender();
    });
  window.addEventListener("jobconnect:signed-out", updateNav);
}

// -- Google sign-in ---------------------------------------------------------------------

function loadGoogle() {
  if (googleReady) return googleReady;
  googleReady = new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = GOOGLE_SCRIPT;
    script.async = true;
    script.onload = () => {
      window.google.accounts.id.initialize({
        client_id: config.googleClientId,
        callback: onGoogleCredential,
        ux_mode: "popup",
      });
      resolve(window.google);
    };
    script.onerror = () => {
      googleReady = null;
      reject(new Error("Google sign-in could not be loaded."));
    };
    document.head.appendChild(script);
  });
  return googleReady;
}

let signInMessage = null;

async function onGoogleCredential(response) {
  try {
    const session = await api.signInWithGoogle(response.credential);
    setSession({
      access_token: session.access_token,
      expires_at: session.expires_at,
      user: session.user,
    });
    forgetMe();
    updateNav();
    // Find jobs ranks the jobs for the saved resume, or offers to add one
    goTo(MATCH_ROUTE);
  } catch (error) {
    if (signInMessage) replace(signInMessage, alertBox("error", error.message));
  }
}

function signInCard(note) {
  signInMessage = el("div", { "aria-live": "assertive" });
  const buttonSlot = el("div", { class: "google-button" });
  if (config.googleClientId) {
    loadGoogle()
      .then((google) => google.accounts.id.renderButton(buttonSlot, {
        theme: "outline", size: "large", text: "signin_with", shape: "rectangular",
      }))
      .catch((error) => replace(signInMessage, alertBox("error", error.message)));
  } else {
    buttonSlot.appendChild(alertBox("info", "Sign-in is not set up on this site yet."));
  }
  return el("section", { class: "card narrow" },
    el("h1", { tabindex: "-1" }, "Sign in"),
    note ? alertBox("info", note) : null,
    el("p", {}, "Sign in with your Google account to:"),
    el("ul", { class: "plain-list bullets" },
      el("li", {}, "Keep your resume, so you do not have to upload it each time"),
      el("li", {}, "Save jobs and keep track of the ones you apply to"),
      el("li", {}, "Save corrections to what was read from it"),
      el("li", {}, "Get an email once a week with new jobs that match (you choose)")),
    el("p", { class: "small muted" },
      "You can download or delete your resume, or delete your whole account, at any time."),
    buttonSlot,
    signInMessage,
    el("p", { class: "small muted signin-skip" },
      "You do not need an account to search. ",
      el("a", { href: "#/" }, "Find jobs without signing in")));
}

// -- the account page --------------------------------------------------------------------

export function renderAccount(main) {
  rerender = () => {
    if (onAccountPage()) renderAccount(main);
  };
  if (accounts.enabled === null) {
    replace(main, el("div", { class: "container container-narrow page" },
      el("h1", { tabindex: "-1" }, "My account"),
      el("p", { class: "loading", role: "status" }, "Loading...")));
    return;
  }
  if (!accounts.enabled) {
    replace(main, el("div", { class: "container container-narrow page" },
      el("section", { class: "card narrow" },
        el("h1", { tabindex: "-1" }, "My account"),
        alertBox("info", "Sign-in is not available yet. You can still upload a resume and "
          + "see matching jobs without an account."),
        el("a", { class: "button button-primary", href: MATCH_ROUTE }, "Find jobs"))));
    return;
  }
  if (!getSession()) {
    replace(main, el("div", { class: "container container-narrow page" }, signInCard(pendingNote)));
    pendingNote = null;
    return;
  }

  const page = el("div", { class: "container container-narrow page" },
    el("h1", { tabindex: "-1" }, "My account"),
    el("p", { class: "loading", role: "status" }, "Loading your account..."));
  replace(main, page);
  loadMe()
    .then((me) => {
      if (!onAccountPage() || !page.isConnected) return;
      replace(page, ...accountSections(me));
      focusHeading(page);
    })
    .catch((error) => {
      if (error.status === 401 || !page.isConnected) return; // signed out; the page re-renders
      replace(page, el("h1", { tabindex: "-1" }, "My account"),
        alertBox("error", error.message));
    });
}

let pendingNote = null;

window.addEventListener("jobconnect:signed-out", (event) => {
  forgetMe();
  pendingNote = event.detail && event.detail.code === "session_expired"
    ? "Your session ended. Please sign in again." : null;
});

function signOut(note) {
  clearSession();
  forgetMe();
  if (window.google && window.google.accounts) window.google.accounts.id.disableAutoSelect();
  pendingNote = note || null;
  updateNav();
  goTo(ACCOUNT_ROUTE);
}

function accountSections(me) {
  const user = me.user;
  return [
    el("div", { class: "account-head" },
      el("div", {},
        el("h1", { tabindex: "-1" }, "My account"),
        el("p", { class: "muted" }, `Signed in as ${user.name ? `${user.name} (${user.email})`
          : user.email}`)),
      el("button", { type: "button", class: "button button-secondary", onclick: () => signOut() },
        "Sign out")),
    el("div", { class: "account-grid" },
      el("div", { class: "account-main" }, resumeSection(me)),
      el("div", { class: "account-side" },
        emailSection(me),
        deleteSection())),
  ];
}

// -- stored resume and its profile ---------------------------------------------------------

function jobsLink(text = "See your job matches") {
  return el("a", { class: "button button-primary", href: MATCH_ROUTE }, text);
}

function resumeSection(me) {
  const message = el("div", { "aria-live": "assertive" });
  const fileInput = el("input", {
    type: "file", id: "account-file", accept: ".pdf,.docx,.txt", class: "file-input",
  });
  const resume = me.resume;
  const uploadLabel = resume ? "Replace with a new file" : "Choose your resume";

  fileInput.addEventListener("change", async () => {
    const file = fileInput.files[0];
    const problem = checkFile(file);
    if (problem) {
      replace(message, alertBox("error", problem));
      return;
    }
    replace(message, el("p", { class: "loading", role: "status" },
      "Reading and saving your resume. This can take up to a minute."));
    fileInput.disabled = true;
    try {
      const stored = await api.storeResume(file);
      forgetMe();
      flash = stored.reused
        ? "This is the same file as before, so your saved profile and corrections were kept."
        : "Your resume was saved. Check what we read from it below.";
      rerender();
    } catch (error) {
      replace(message, alertBox("error", error.message));
      fileInput.disabled = false;
      fileInput.value = "";
    }
  });

  const uploadButton = el("label", {
    for: "account-file", class: `button ${resume ? "button-secondary" : "button-primary"}`,
  }, uploadLabel);

  if (!resume) {
    return el("section", { class: "card", "aria-labelledby": "resume-title" },
      el("h2", { id: "resume-title", class: "card-title" }, "Your resume"),
      takeFlash(),
      el("p", {}, "No resume is saved yet. Save one to see your matches on Find jobs any time "
        + "without uploading it again, and to get the weekly email."),
      el("p", { class: "small muted" },
        `PDF, Word (.docx), or text file, up to ${MAX_FILE_MB} MB.`),
      fileInput, uploadButton, message);
  }

  const profile = editableProfile(resume.profile);
  const saveButton = el("button", { type: "button", class: "button button-primary" },
    "Save corrections");
  const saveMessage = el("div", { "aria-live": "polite" });
  saveButton.addEventListener("click", async () => {
    saveButton.disabled = true;
    try {
      await api.saveProfile(profile);
      forgetMe();
      replace(saveMessage, alertBox("success", "Your corrections were saved. Your matches and "
        + "weekly email now use them.", el("p", {}, el("a", { href: MATCH_ROUTE },
        "See your job matches"))));
    } catch (error) {
      replace(saveMessage, alertBox("error", error.message));
    } finally {
      saveButton.disabled = false;
    }
  });

  return el("section", { class: "card", "aria-labelledby": "resume-title" },
    el("div", { class: "card-head" },
      el("h2", { id: "resume-title", class: "card-title" }, "Your resume"),
      jobsLink()),
    takeFlash(),
    el("dl", { class: "facts" },
      el("dt", {}, "File"), el("dd", {}, `${resume.filename} (${formatSize(resume.file_size)})`),
      el("dt", {}, "Uploaded"), el("dd", {}, formatDateTime(resume.uploaded_at)),
      el("dt", {}, "Read by"), el("dd", {}, resume.read_by_ai ? "The AI resume reader"
        : "The standard resume reader"),
      resume.edited ? [el("dt", {}, "Changes"), el("dd", {}, "You corrected this profile")]
        : null),
    el("div", { class: "button-row" },
      el("button", { type: "button", class: "button button-secondary",
        onclick: () => download(resume, message) }, "Download"),
      fileInput, uploadButton,
      el("button", { type: "button", class: "button button-danger",
        onclick: () => removeResume(message) }, "Delete resume")),
    message,
    el("h3", { class: "section-title" }, "What we read from it"),
    el("p", { class: "small muted" },
      "Fix anything that is wrong or missing, then save. Your matches and weekly email use "
      + "this."),
    profileEditor(profile, { idPrefix: "account" }),
    el("div", { class: "form-actions" }, saveButton),
    saveMessage);
}

let flash = null;

function takeFlash() {
  const text = flash;
  flash = null;
  return text ? alertBox("success", text) : null;
}

async function download(resume, message) {
  try {
    const response = await api.downloadResume();
    const blob = await response.blob();
    const url = URL.createObjectURL(blob);
    const link = el("a", { href: url, download: resume.filename });
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 10_000);
  } catch (error) {
    replace(message, alertBox("error", error.message));
  }
}

async function removeResume(message) {
  if (!window.confirm("Delete your saved resume and what was read from it? This cannot be "
    + "undone.")) return;
  try {
    await api.deleteResume();
    forgetMe();
    flash = "Your resume was deleted.";
    rerender();
  } catch (error) {
    replace(message, alertBox("error", error.message));
  }
}

// -- weekly email --------------------------------------------------------------------------

function emailSection(me) {
  const prefs = me.preferences;
  const message = el("div", { "aria-live": "polite" });
  const optIn = el("input", { type: "checkbox", id: "pref-opt-in", checked: prefs.digest_opt_in });
  const city = el("input", {
    type: "text", id: "pref-city", maxlength: "100", value: prefs.digest_location || "",
    placeholder: "e.g. Jackson",
  });
  const remote = el("input", {
    type: "checkbox", id: "pref-remote", checked: prefs.digest_include_remote,
  });
  const remoteOnly = el("input", {
    type: "checkbox", id: "pref-remote-only", checked: prefs.digest_remote_only,
  });
  const save = el("button", { type: "submit", class: "button button-primary" }, "Save");

  const form = el("form", { class: "card", "aria-labelledby": "email-title", novalidate: true },
    el("h2", { id: "email-title", class: "card-title" }, "Weekly job email"),
    el("div", { class: "check-row" }, optIn,
      el("label", { for: "pref-opt-in" }, `Email me new matching jobs once a week at ${me.user.email}`)),
    me.resume ? null : el("p", { class: "small muted" },
      "Emails start once you have saved a resume."),
    el("div", { class: "field" }, el("label", { for: "pref-city" }, "City (optional)"), city),
    el("div", { class: "check-row" }, remote,
      el("label", { for: "pref-remote" }, "Include remote jobs")),
    el("div", { class: "check-row" }, remoteOnly,
      el("label", { for: "pref-remote-only" }, "Remote jobs only")),
    el("div", { class: "form-actions" }, save),
    message,
    el("p", { class: "small muted" },
      "Each email lists up to 5 jobs you have not been sent before, with a link to stop the "
      + "emails. The city and remote choices are also where your matches on Find jobs start."));

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    save.disabled = true;
    try {
      await api.savePreferences({
        digest_opt_in: optIn.checked,
        digest_location: city.value.trim() || null,
        digest_include_remote: remote.checked,
        digest_remote_only: remoteOnly.checked,
      });
      forgetMe();
      window.dispatchEvent(new CustomEvent("jobconnect:preferences-saved"));
      replace(message, alertBox("success", "Saved."));
    } catch (error) {
      replace(message, alertBox("error", error.message));
    } finally {
      save.disabled = false;
    }
  });
  return form;
}

// -- delete account -------------------------------------------------------------------------

function deleteSection() {
  const message = el("div", { "aria-live": "assertive" });
  const button = el("button", { type: "button", class: "button button-danger" },
    "Delete my account");
  button.addEventListener("click", async () => {
    if (!window.confirm("Delete your account, your saved resume, your saved jobs, and your "
      + "email settings? This cannot be undone.")) return;
    button.disabled = true;
    try {
      await api.deleteAccount();
      signOut("Your account and everything saved with it were deleted.");
    } catch (error) {
      replace(message, alertBox("error", error instanceof ApiError ? error.message
        : "Something went wrong."));
      button.disabled = false;
    }
  });
  return el("section", { class: "card", "aria-labelledby": "delete-title" },
    el("h2", { id: "delete-title", class: "card-title" }, "Delete account"),
    el("p", { class: "small" },
      "Deletes your account, your saved resume and what was read from it, your saved jobs "
      + "and notes, your email settings, and the list of jobs already emailed to you."),
    button, message);
}
