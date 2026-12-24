// Keep chat text literal except for explicit math. Skip code and escaped dollars.
export function formulas(text) {
  const result = [];
  const tokens = /`{3}[\s\S]*?`{3}|`[^`\n]*`|\\.|\$\$?/g;
  let start = -1, delimiter;
  for (const match of text.matchAll(tokens)) {
    const token = match[0];
    if (!token.startsWith("$")) continue;
    const end = match.index;
    if (start !== -1 && delimiter === token) {
      const latex = text.slice(start + token.length, end);
      if (latex.trim() && (token === "$$" || !/^\s|\s$|\n/.test(latex))) {
        result.push({ start, end: end + token.length, latex, display: token === "$$" });
        start = -1;
        continue;
      }
    }
    start = end;
    delimiter = token;
  }
  return result;
}

export function formulaSelection(text, start, end) {
  const current = formulas(text).find(f =>
    start === end ? f.start < start && start < f.end : start === f.start && end === f.end);
  return current ? { ...current, editing: true } : { start, end, latex: "", display: false, editing: false };
}

// A line break starts a new child when a batch of branch questions is submitted.
export function singleLineLatex(latex) {
  return latex.trim().replace(/[\r\n]+/g, " ");
}

export function formulaMarkdown(latex, display) {
  const delimiter = display ? "$$" : "$";
  return delimiter + singleLineLatex(latex) + delimiter;
}

export function insertFormula(text, { start, end }, markdown) {
  const before = text.slice(0, start);
  const after = text.slice(end);
  // Separate adjacent math delimiters so two inline formulas don't become a display pair.
  const inserted = (before.endsWith("$") ? " " : "") + markdown + (after.startsWith("$") ? " " : "");
  return { text: before + inserted + after, caret: start + inserted.length };
}

const historyKey = "rtc-formulas-v1";

export function recentFormulas() {
  try {
    const items = JSON.parse(localStorage.getItem(historyKey));
    return Array.isArray(items) ? items.filter(f => typeof f?.latex === "string" && typeof f.display === "boolean").slice(0, 30) : [];
  } catch {
    return [];
  }
}

export function rememberFormula(latex, display) {
  const list = [{ latex, display }, ...recentFormulas().filter(f => f.latex !== latex)].slice(0, 30);
  try {
    localStorage.setItem(historyKey, JSON.stringify(list));
  } catch {
    // Storage may be disabled. Insertion and copying must still work.
  }
  return list;
}
