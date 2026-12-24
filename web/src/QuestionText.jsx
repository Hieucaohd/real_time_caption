import { memo } from "react";
import katex from "katex";
import { formulas } from "./formulas";

export function mathHtml(latex, displayMode = false) {
  try {
    return katex.renderToString(latex, { displayMode, trust: false, strict: "ignore", maxSize: 12 });
  } catch {
    return null;
  }
}

export default memo(function QuestionText({ text }) {
  if (!text?.includes("$")) return text;
  const parts = [];
  let offset = 0;
  for (const { start, end, latex, display } of formulas(text)) {
    const html = mathHtml(latex, display);
    if (!html) continue;
    parts.push(text.slice(offset, start), <span key={start} className={display ? "question-equation" : "question-inline"}
      dangerouslySetInnerHTML={{ __html: html }} />);
    offset = end;
  }
  return [...parts, text.slice(offset)];
});
