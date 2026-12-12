// Small helpers for building the page. All text goes in with textContent, never innerHTML,
// because job postings and resume text come from outside and must not run as HTML.

/**
 * el("div", {class: "card", onclick: fn}, "text", childNode, [more, children])
 * Attributes starting with "on" become event listeners; null/false values are skipped.
 */
export function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on") && typeof value === "function") {
      node.addEventListener(key.slice(2).toLowerCase(), value);
    } else if (key === "class") {
      node.className = value;
    } else if (value === true) {
      node.setAttribute(key, "");
    } else {
      node.setAttribute(key, String(value));
    }
  }
  append(node, children);
  return node;
}

function append(node, children) {
  for (const child of children) {
    if (child === null || child === undefined || child === false) continue;
    if (Array.isArray(child)) append(node, child);
    else if (child instanceof Node) node.appendChild(child);
    else node.appendChild(document.createTextNode(String(child)));
  }
}

export function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
  return node;
}

export function replace(node, ...children) {
  clear(node);
  append(node, children);
  return node;
}

/** A bar for a 0-1 value, with the word for screen readers instead of a number. */
export function bar(value, label, tone = "") {
  const fill = el("span", { class: "bar-fill" });
  // Set through the style object: the page's security policy blocks style attributes
  fill.style.width = `${(Math.max(0, Math.min(1, value || 0)) * 100).toFixed(0)}%`;
  return el("span", { class: `bar ${tone}`, role: "img", "aria-label": label }, fill);
}
