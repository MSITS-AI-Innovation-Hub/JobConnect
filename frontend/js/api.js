// Calls to the JobConnect API (docs/API.md). Every failure becomes {status, code, message}.

import { NETWORK_ERROR, errorFromResponse } from "./format.js";

const config = window.JOBCONNECT_CONFIG || {};
const TOKEN_KEY = "jobconnect.session";
// Reading a resume with the AI reader can take up to about 50 seconds when Bedrock is slow
const TIMEOUT_MS = 90_000;

export function apiBaseUrl() {
  // A developer can point a local copy at another API from the browser console:
  // localStorage.setItem("jobconnect.apiBaseUrl", "https://...")
  let override = null;
  try {
    override = localStorage.getItem("jobconnect.apiBaseUrl");
  } catch {
    override = null;
  }
  return (override || config.apiBaseUrl || "http://localhost:8000").replace(/\/+$/, "");
}

// -- session (kept for this browser tab only) -------------------------------------------

// Used when sessionStorage is blocked (some private modes): lasts until the page reloads
let memorySession = null;

export function getSession() {
  let session = memorySession;
  try {
    const stored = sessionStorage.getItem(TOKEN_KEY);
    if (stored) session = JSON.parse(stored);
  } catch {
    // unreadable or blocked storage: keep the in-memory copy
  }
  if (session && session.access_token && new Date(session.expires_at) > new Date()) {
    return session;
  }
  if (session) clearSession();
  return null;
}

export function setSession(session) {
  memorySession = session;
  try {
    sessionStorage.setItem(TOKEN_KEY, JSON.stringify(session));
  } catch {
    // blocked storage: the in-memory copy is used
  }
}

export function clearSession() {
  memorySession = null;
  try {
    sessionStorage.removeItem(TOKEN_KEY);
  } catch {
    // ignore
  }
  // Pages drop what they keep for the signed-in person (saved jobs, builder answers), so
  // the next person on a shared computer does not see it
  window.dispatchEvent(new CustomEvent("jobconnect:session-cleared"));
}

function token() {
  const session = getSession();
  return session ? session.access_token : null;
}

// -- requests --------------------------------------------------------------------------

export class ApiError extends Error {
  constructor({ status, code, message }) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

async function request(path, { method = "GET", body, form, auth = false, raw = false } = {}) {
  const headers = {};
  const sentToken = auth ? token() : null;
  if (sentToken) headers.Authorization = `Bearer ${sentToken}`;
  let payload;
  if (form) {
    payload = form; // the browser sets the multipart boundary itself
  } else if (body !== undefined) {
    headers["Content-Type"] = "application/json";
    payload = JSON.stringify(body);
  }
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), TIMEOUT_MS);
  let response;
  try {
    response = await fetch(apiBaseUrl() + path, {
      method, headers, body: payload, signal: controller.signal,
    });
  } catch {
    throw new ApiError(NETWORK_ERROR);
  } finally {
    clearTimeout(timer);
  }
  if (response.ok && raw) return response;
  let data = null;
  if (response.status !== 204) {
    try {
      data = await response.json();
    } catch {
      data = null;
    }
  }
  if (!response.ok) {
    const error = new ApiError(errorFromResponse(response.status, data));
    // Only a session that was sent and refused has ended; a visitor who never signed in
    // also gets 401 from the sign-in check, and must not be sent to the sign-in page
    if (sentToken && error.status === 401) {
      clearSession();
      window.dispatchEvent(new CustomEvent("jobconnect:signed-out", { detail: error }));
    }
    throw error;
  }
  return data;
}

function uploadForm(file, options = {}) {
  const form = new FormData();
  form.append("file", file, file.name);
  for (const [key, value] of Object.entries(options)) {
    if (value !== null && value !== undefined && value !== "") form.append(key, String(value));
  }
  return form;
}

export const api = {
  status: () => request("/status"),
  recommend: (file, filters) => request("/recommendations", {
    method: "POST", form: uploadForm(file, filters),
  }),
  recommendProfile: (profile, filters) => request("/recommendations/profile", {
    method: "POST", body: { profile, ...filters },
  }),
  job: (id) => request(`/jobs/${encodeURIComponent(id)}`),
  // One page of open jobs without a resume; query is a URLSearchParams string
  browseJobs: (query) => request(`/jobs?${query}`),
  // The builder's formatted resume: "pdf" or "docx" (a Response to save), or "preview"
  buildResume: (draft, format) => request(`/resumes/build?format=${format}`, {
    method: "POST", body: draft, raw: format !== "preview",
  }),

  // Accounts (only when the server has ACCOUNTS_ENABLED)
  accountsProbe: () => request("/me", { auth: true }),
  signInWithGoogle: (credential) => request("/auth/google", {
    method: "POST", body: { credential },
  }),
  me: () => request("/me", { auth: true }),
  savePreferences: (preferences) => request("/me/preferences", {
    method: "PUT", body: preferences, auth: true,
  }),
  storeResume: (file) => request("/me/resume", {
    method: "PUT", form: uploadForm(file), auth: true,
  }),
  saveProfile: (profile) => request("/me/profile", { method: "PUT", body: profile, auth: true }),
  downloadResume: () => request("/me/resume/file", { auth: true, raw: true }),
  deleteResume: () => request("/me/resume", { method: "DELETE", auth: true }),
  myRecommendations: (params) => {
    const query = new URLSearchParams();
    for (const [key, value] of Object.entries(params || {})) {
      // An empty location is sent on purpose: it means anywhere, while leaving it out
      // would use the city saved in the email settings
      if (value !== null && value !== undefined) query.set(key, String(value));
    }
    return request(`/me/recommendations?${query}`, { auth: true });
  },
  savedJobs: () => request("/me/saved-jobs", { auth: true }),
  saveJob: (jobId, body) => request(`/me/saved-jobs/${encodeURIComponent(jobId)}`, {
    method: "PUT", body, auth: true,
  }),
  unsaveJob: (jobId) => request(`/me/saved-jobs/${encodeURIComponent(jobId)}`, {
    method: "DELETE", auth: true,
  }),
  deleteAccount: () => request("/me", { method: "DELETE", auth: true }),
};
