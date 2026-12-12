// Turn a job posting's text into headings, paragraphs, and bullet lists, so it is easy to
// read. Many postings arrive as one long paragraph: headings marked "**About the role**",
// bullets as " + ", and labels such as "Benefits:". Legal text (equal opportunity,
// disclaimers) is set apart so it can be shown folded. No page access: tested in Node.

// A bold phrase this short, not ending a sentence, is a heading ("**Work model**")
const MAX_HEADING_WORDS = 12;
// A short phrase just before a list, with no end punctuation, is that list's heading
// ("... company assets. Duties and Essential Job Functions + Provide ...")
const MAX_LIST_HEADING_WORDS = 8;

// Labels that start a part of a posting written without bold ("Benefits: ...")
const LABELS = [
  "Job Details General Summary", "General Summary", "Job Summary", "Position Summary",
  "Summary", "Overview", "Position Overview", "Job Description", "Description",
  "Responsibilities", "Key Responsibilities", "Essential Duties and Responsibilities",
  "Essential Functions", "Duties", "Qualifications", "Minimum Qualifications",
  "Required Qualifications", "Preferred Qualifications", "Requirements", "Education",
  "Experience", "Skills", "Certifications", "Certification", "License", "Licenses",
  "Schedule", "Shift", "Hours", "Location", "Travel", "Physical Demands",
  "Physical Requirements", "Mental Demands", "Special Demands", "Working Conditions",
  "Benefits", "Salary Range", "Salary", "Pay Rate", "Pay", "Compensation", "Reports To",
  "Supervises", "Disclaimer", "Note",
];
const LABEL_RE = new RegExp(
  `(^|[.!?]\\s+)(${LABELS.map((l) => l.replace(/ /g, "\\s+")).join("|")})\\s*:\\s*`, "gi");
// The same labels inside a bullet, which has no full stop before them ("... Plan Disclaimer:")
const ITEM_LABEL_RE = new RegExp(
  `\\s(${LABELS.map((l) => l.replace(/ /g, "\\s+")).join("|")})\\s*:\\s`);
// "Required: ..." at the start of a line (the requirements text JobConnect builds)
const LINE_LABEL_RE = /^([A-Z][A-Za-z'/ ]{1,32}?):\s+(\S.*)$/;

const INLINE_BULLET_RE = /\s+[+•▪●·]\s+(?=\S)/;
const LINE_BULLET_RE = /^\s*(?:[-*+•▪●·]|\d{1,2}[.)])\s+/;
const HEADING_MARK = "\u0001";

const LEGAL_RE = new RegExp([
  "equal (?:employment )?opportunity", "\\bEEO\\b", "without regard to",
  "regardless of (?:race|age|sex|gender|religion|color|national)",
  "reasonable accommodation", "accommodation request", "E-Verify", "fair chance",
  "criminal histor", "protected (?:veteran|by law|characteristic)",
  "affirmative action", "reserves the right", "pay transparency",
  "is accurate as of the date", "subject to applicable law",
].join("|"), "i");
const LEGAL_HEADING_RE = /disclaimer|equal (?:employment )?opportunity|\bEEO\b|fair chance|applicants? (?:in|from)|e-verify|accommodation/i;

function words(text) {
  return text.trim().split(/\s+/).filter(Boolean).length;
}

function sentences(text) {
  return text.split(/(?<=[.!?])\s+(?=[A-Z0-9"(])/).filter((s) => s.trim());
}

function cleanMarkdown(text) {
  return text
    .replace(/\*\*|__/g, "")
    .replace(/^[ \t]*#{1,6}[ \t]+/gm, "");
}

/**
 * Mark bold headings and "#" headings as lines of their own. A bold label with a short
 * value after it ("**Shift:** Days") becomes a "Label: value" line instead.
 */
function markHeadings(text) {
  return text
    .replace(/\*\*([^*\n]{1,120}?)\*\*/g, (whole, inner, offset, all) => {
      const phrase = inner.trim().replace(/\s*:$/, ":");
      // Bold inside a sentence is emphasis ("leadership for **Logging** capabilities"): a
      // heading starts a sentence or line, ends with ":", or is followed by a new sentence
      // or a list
      const before = all.slice(0, offset).trimEnd();
      const after = all.slice(offset + whole.length);
      const starts = !before || /[.!?:\n]$|\*\*$/.test(before);
      const leads = phrase.endsWith(":") || /^\s*(?:[A-Z0-9"(+\u2022]|\*\*|$)/.test(after);
      const isHeading = (starts || leads) && /^[A-Z0-9"(]/.test(phrase)
        && words(phrase) <= MAX_HEADING_WORDS && !/[.!?]$/.test(phrase);
      if (!isHeading) return inner;
      if (phrase.endsWith(":") && !/^\s*[+\u2022]/.test(after)) {
        const rest = after.split(/\*\*|\n/)[0];
        if (words(rest) <= MAX_HEADING_WORDS) return `\n${phrase} `;
      }
      return `\n${HEADING_MARK}${phrase}\n`;
    })
    .replace(/^[ \t]*#{1,6}[ \t]+(.+)$/gm, `${HEADING_MARK}$1`);
}

/** A short phrase without end punctuation, like a heading ("What you'll do..." too). */
function headingLike(text, maxWords = MAX_LIST_HEADING_WORDS) {
  const t = text.trim().replace(/\s*(?:\.\.\.|\u2026)$/, "");
  return t.length > 1 && /^[A-Z0-9"(]/.test(t) && words(t) <= maxWords && !/[.!?,;]$/.test(t);
}

/** Paragraphs from running text, cut where a known label ("Benefits:") starts. */
function labeledParagraphs(text) {
  const out = [];
  const found = [...text.matchAll(LABEL_RE)];
  let start = 0;
  let label = null;
  for (const match of found) {
    const at = match.index + match[1].length;
    const before = text.slice(start, at).trim();
    if (before || label) out.push({ type: "p", label, text: before.replace(/^[:\s]+/, "") });
    label = match[2].replace(/\s+/g, " ");
    start = match.index + match[0].length;
  }
  const rest = text.slice(start).trim();
  if (rest || label) out.push({ type: "p", label, text: rest.replace(/^[:\s]+/, "") });
  return out.filter((b) => b.text || b.label);
}

/**
 * Split a lead-in before a list: its last short phrase can be the list's heading, or, after
 * a colon, its first item ("We offer: Health insurance + Paid time off").
 */
function splitLead(lead) {
  const trimmed = lead.trim();
  if (!trimmed) return { text: "", heading: null };
  const colon = trimmed.match(/^(.*:)\s+([^:]+)$/s);
  if (colon && words(colon[2]) <= MAX_HEADING_WORDS && !/[.!?]\s/.test(colon[2])) {
    return { text: colon[1], heading: null, firstItem: colon[2].trim() };
  }
  // "Candidates will stand out if they have:" stays a sentence that leads into the list
  if (/:$/.test(trimmed)) return { text: trimmed, heading: null };
  const cut = trimmed.match(/^(.*[.!?:])\s+([^.!?:]+)$/s);
  if (cut && headingLike(cut[2])) return { text: cut[1], heading: cut[2].trim() };
  if (headingLike(trimmed)) return { text: "", heading: trimmed };
  return { text: trimmed, heading: null };
}

/** Blocks for one line of text: paragraphs, then any " + " bullets in it. */
function lineBlocks(line) {
  const blocks = [];
  const parts = line.split(INLINE_BULLET_RE);
  const lead = parts.shift();
  if (!parts.length) {
    const labeled = line.match(LINE_LABEL_RE);
    if (labeled && words(labeled[1]) <= 5) {
      return [{ type: "p", label: labeled[1], text: labeled[2].trim() }];
    }
    return labeledParagraphs(line);
  }
  const { text, heading, firstItem } = splitLead(lead);
  if (text) blocks.push(...labeledParagraphs(text));
  if (heading) blocks.push({ type: "h", text: heading, minor: true });
  let items = firstItem ? [firstItem] : [];
  const flush = () => {
    if (items.length) blocks.push({ type: "ul", items });
    items = [];
  };
  parts.forEach((part, i) => {
    let item = part.trim();
    // A label inside an item starts the text after the list ("... Plan Disclaimer: The ...")
    const labelAt = item.match(ITEM_LABEL_RE);
    let after = null;
    if (labelAt) {
      after = item.slice(labelAt.index + 1);
      item = item.slice(0, labelAt.index).trim();
    }
    let nextHeading = null;
    if (!after && i < parts.length - 1) {
      // "... take out trash. Qualifications + Must be ..." ends this item, starts a heading
      const cut = item.match(/^(.*[.!?])\s+([^.!?]+)$/s);
      if (cut && headingLike(cut[2])) {
        item = cut[1];
        nextHeading = cut[2].trim();
      }
    } else if (!after && i === parts.length - 1) {
      // The last item often runs on into the next paragraph
      const all = sentences(item);
      if (all.length >= 3) {
        item = all[0];
        after = all.slice(1).join(" ");
      }
    }
    if (item) items.push(item.replace(/[;,]$/, ""));
    if (nextHeading) {
      flush();
      blocks.push({ type: "h", text: nextHeading, minor: true });
    }
    if (after) {
      flush();
      blocks.push(...labeledParagraphs(after));
    }
  });
  flush();
  return blocks;
}

/** Move legal sentences and sections into their own list. */
function setApartLegal(blocks) {
  const kept = [];
  const legal = [];
  let inLegalSection = false;
  for (const block of blocks) {
    if (block.type === "h") {
      inLegalSection = LEGAL_HEADING_RE.test(block.text);
      if (!inLegalSection) kept.push(block);
      continue;
    }
    if (inLegalSection) {
      legal.push(...(block.type === "ul" ? block.items : sentences(block.text)));
      continue;
    }
    if (block.type === "p") {
      if (block.label && LEGAL_HEADING_RE.test(block.label)) {
        legal.push(...sentences(block.text));
        continue;
      }
      const keep = [];
      for (const sentence of sentences(block.text)) {
        (LEGAL_RE.test(sentence) ? legal : keep).push(sentence);
      }
      if (keep.length || block.label) kept.push({ ...block, text: keep.join(" ") });
      continue;
    }
    kept.push(block);
  }
  return { blocks: kept, legal };
}

/**
 * Short lines in a row ("Benefits", "Dental", "Vision") are a heading and a list, not many
 * headings; a short line at the very end is plain text.
 */
function shortLineRuns(blocks) {
  const out = [];
  for (let i = 0; i < blocks.length; i += 1) {
    const block = blocks[i];
    if (block.type !== "h" || !block.fromLine) {
      out.push(block);
      continue;
    }
    let j = i;
    while (j + 1 < blocks.length && blocks[j + 1].type === "h" && blocks[j + 1].fromLine) j += 1;
    const run = blocks.slice(i, j + 1);
    if (run.length >= 2) {
      out.push({ type: "h", text: run[0].text, minor: true });
      out.push({ type: "ul", items: run.slice(1).map((b) => b.text) });
    } else if (j === blocks.length - 1) {
      out.push({ type: "p", label: null, text: block.text });
    } else {
      out.push(block);
    }
    i = j;
  }
  return out;
}

// A paragraph longer than this is split into groups of a few sentences
const LONG_PARAGRAPH = 500;
const SENTENCES_PER_PARAGRAPH = 3;

/** Long paragraphs as several short ones (the label stays on the first). */
function splitLong(block) {
  if (block.type !== "p" || block.text.length <= LONG_PARAGRAPH) return [block];
  const all = sentences(block.text);
  const out = [];
  for (let i = 0; i < all.length; i += SENTENCES_PER_PARAGRAPH) {
    out.push({ type: "p", label: i === 0 ? block.label : null,
      text: all.slice(i, i + SENTENCES_PER_PARAGRAPH).join(" ") });
  }
  return out;
}

/** Drop headings with nothing under them and join lists that follow each other. */
function tidy(blocks) {
  const out = [];
  blocks.forEach((block, i) => {
    if (block.type === "h") {
      // A heading with nothing after it at all
      if (!blocks.slice(i + 1).some((b) => b.type !== "h")) return;
    }
    const last = out[out.length - 1];
    if (block.type === "ul" && last && last.type === "ul") {
      last.items.push(...block.items);
      return;
    }
    out.push(block);
  });
  return out;
}

/**
 * The posting as blocks to draw: { type: "h", text, minor }, { type: "p", label, text },
 * and { type: "ul", items }; plus legal sentences to show folded.
 */
export function formatPosting(text) {
  const source = (text || "").replace(/\r\n?/g, "\n").replace(/[ \t]+/g, " ").trim();
  if (!source) return { blocks: [], legal: [] };
  const marked = cleanMarkdown(markHeadings(source));
  // "Time Type:" on one line and "Full time" on the next read as "Time Type: Full time"
  const lines = [];
  for (const raw of marked.split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const last = lines[lines.length - 1];
    if (last && !last.startsWith(HEADING_MARK) && /:$/.test(last) && words(last) <= 5
        && words(line) <= MAX_HEADING_WORDS && !/:$/.test(line) && !LINE_BULLET_RE.test(line)) {
      lines[lines.length - 1] = `${last} ${line}`;
    } else {
      lines.push(line);
    }
  }
  const blocks = [];
  for (const line of lines) {
    if (line.startsWith(HEADING_MARK)) {
      const heading = line.slice(1).trim();
      if (heading) blocks.push({ type: "h", text: heading, minor: false });
      continue;
    }
    if (LINE_BULLET_RE.test(line)) {
      // "+ One + Two + Three" on one line is several bullets, not one
      if (/^[+\u2022\u25aa\u25cf\u00b7]\s/.test(line) && INLINE_BULLET_RE.test(line)) {
        blocks.push(...lineBlocks(` ${line}`));
      } else {
        blocks.push({ type: "ul", items: [line.replace(LINE_BULLET_RE, "").trim()] });
      }
      continue;
    }
    // A short line of its own, or one ending with ":", reads as a heading
    if ((headingLike(line, 6) && !LINE_LABEL_RE.test(line))
        || (/:$/.test(line) && words(line) <= MAX_HEADING_WORDS)) {
      blocks.push({ type: "h", text: line.replace(/\s*(?:\.\.\.|\u2026)$/, ""), minor: true,
        fromLine: true });
      continue;
    }
    blocks.push(...lineBlocks(line));
  }
  const { blocks: kept, legal } = setApartLegal(shortLineRuns(blocks));
  return { blocks: tidy(kept).flatMap(splitLong), legal };
}
