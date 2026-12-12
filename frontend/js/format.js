// Pure helpers with no DOM access, so they can be tested with `node --test`.

export const MAX_FILE_MB = 5;
export const FILE_TYPES = ["pdf", "docx", "txt"];

// Same thresholds as the weekly email (src/jobconnect/accounts/digest.py). The score is a
// match score, not a chance of being hired, so it is shown as a word and a bar, never a
// percentage.
const STRONG = 0.75;
const GOOD = 0.6;

export function matchLabel(score) {
  if (score >= STRONG) return { text: "Strong match", tone: "strong" };
  if (score >= GOOD) return { text: "Good match", tone: "good" };
  return { text: "Fair match", tone: "fair" };
}

/** "Above your experience" or "Below your experience" when the job level lowered the score. */
export function levelWord(match) {
  if (!match || match.level_fit === undefined || match.level_fit === null
    || match.level_fit >= 1) return null;
  return match.job_level === "internship" ? "Below your experience" : "Above your experience";
}

export function partLabel(value) {
  if (value === null || value === undefined) return "Nothing to compare";
  if (value >= 0.75) return "High";
  if (value >= 0.45) return "Medium";
  return "Low";
}

export const CHECK_STATUS = {
  met: { text: "Meets it", tone: "met" },
  not_met: { text: "Below what is asked", tone: "not-met" },
  // The resume does not say it; that is not proof the person lacks it
  not_found: { text: "Not found in your resume", tone: "not-found" },
};

export function checkStatus(status) {
  return CHECK_STATUS[status] || { text: status, tone: "not-found" };
}

/** Only http(s) links are used, so a posting cannot carry a javascript: link. */
export function safeUrl(value) {
  if (!value || typeof value !== "string") return null;
  try {
    const url = new URL(value);
    return url.protocol === "https:" || url.protocol === "http:" ? url.href : null;
  } catch {
    return null;
  }
}

export function fileType(name) {
  const match = /\.([A-Za-z0-9]+)$/.exec(name || "");
  return match ? match[1].toLowerCase() : "";
}

/** A message for a file the server would reject anyway, or null if it looks fine. */
export function checkFile(file) {
  if (!file) return "Choose a resume file first.";
  const type = fileType(file.name);
  if (type === "doc") {
    return "Older .doc files are not supported. Please save the resume as .docx or PDF.";
  }
  if (!FILE_TYPES.includes(type)) return "Please choose a PDF, Word (.docx), or text (.txt) file.";
  if (file.size === 0) return "That file is empty.";
  if (file.size > MAX_FILE_MB * 1024 * 1024) return `The file is larger than ${MAX_FILE_MB} MB.`;
  return null;
}

/**
 * One readable message from any error the API can return:
 * {detail: {code, message}}, FastAPI's {detail: [field errors]}, or no JSON at all.
 */
export function errorFromResponse(status, body) {
  const detail = body && body.detail;
  if (detail && typeof detail === "object" && !Array.isArray(detail) && detail.message) {
    return { status, code: detail.code || "error", message: detail.message };
  }
  if (Array.isArray(detail)) {
    const first = detail[0] || {};
    const field = Array.isArray(first.loc) ? first.loc.filter((p) => p !== "body").join(" ") : "";
    const reason = first.msg || "a value is not valid";
    return {
      status,
      code: "invalid_request",
      message: `Some information could not be used${field ? ` (${field})` : ""}: ${reason}.`,
    };
  }
  if (status === 502 || status === 503 || status === 504) {
    return {
      status,
      code: "service_unavailable",
      message: "The job service is busy or restarting. Please try again in a minute.",
    };
  }
  return { status, code: "error", message: "Something went wrong. Please try again." };
}

export const NETWORK_ERROR = {
  status: 0,
  code: "network",
  message: "Could not reach the job service. Check your connection and try again.",
};

export function formatDate(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

export function formatDateTime(value) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleString("en-US", {
    month: "short", day: "numeric", year: "numeric", hour: "numeric", minute: "2-digit",
  });
}

export function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} bytes`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} KB`;
  return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
}

const LABELS = {
  "full-time": "Full-time", "part-time": "Part-time", "full-or-part-time": "Full or part time",
  contract: "Contract",
  temporary: "Temporary", internship: "Internship",
  remote: "Remote", hybrid: "Hybrid", "on-site": "On-site",
};

export function tagText(value) {
  return LABELS[value] || value;
}

/** Add a skill unless it is blank or already there (ignoring case). */
export function addUnique(list, value) {
  const item = (value || "").trim().replace(/\s+/g, " ");
  if (!item || item.length > 300) return list;
  if (list.some((existing) => existing.toLowerCase() === item.toLowerCase())) return list;
  return [...list, item];
}

export function yearsText(years) {
  if (years === null || years === undefined) return "";
  if (years < 1) {
    const months = Math.max(1, Math.round(years * 12));
    return `${months} month${months === 1 ? "" : "s"}`;
  }
  const rounded = Math.round(years * 10) / 10;
  return `${rounded} year${rounded === 1 ? "" : "s"}`;
}

const DAY_MS = 24 * 60 * 60 * 1000;

/** "Posted today", "Posted 3 days ago", ... or the date once it is over two months old. */
export function postedAgo(value, now = new Date()) {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  const days = Math.floor((now.getTime() - date.getTime()) / DAY_MS);
  if (days <= 0) return "Posted today";
  if (days === 1) return "Posted yesterday";
  if (days < 14) return `Posted ${days} days ago`;
  if (days < 60) return `Posted ${Math.floor(days / 7)} weeks ago`;
  return `Posted ${formatDate(value)}`;
}

/**
 * Posting text without Markdown marks that some sources send ("**Overview**", "## Duties"),
 * which would otherwise show as stray symbols.
 */
export function stripMarkdown(text) {
  return (text || "")
    .replace(/(\*\*|__)(?=\S)([\s\S]*?\S)\1/g, "$2")
    .replace(/\*\*|__/g, "")
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, "");
}

/** Up to two letters for the company badge: "Pine Belt Example Hospital" -> "PB". */
export function initials(name) {
  const words = (name || "").replace(/[^\p{L}\p{N}\s]/gu, " ").split(/\s+/).filter(Boolean);
  if (!words.length) return "?";
  if (words.length === 1) return words[0].slice(0, 2).toUpperCase();
  return (words[0][0] + words[1][0]).toUpperCase();
}

/** "Rn license" style names from the API, with the first letter capitalized. */
export function capitalize(text) {
  if (!text) return "";
  return text.charAt(0).toUpperCase() + text.slice(1);
}

/**
 * "13 miles away" for a distance search. Empty when there is no distance, or under a mile:
 * distances run between town centers, so that is a job in the town that was searched.
 */
export function milesAway(miles) {
  if (miles === null || miles === undefined || !Number.isFinite(Number(miles))) return "";
  const rounded = Math.round(Number(miles));
  if (rounded < 1) return "";
  return rounded === 1 ? "1 mile away" : `${rounded} miles away`;
}
