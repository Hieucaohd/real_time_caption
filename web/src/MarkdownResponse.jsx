import React, { useEffect, useRef, useState } from "react";
import Markdown from "react-markdown";
import remarkGfm from "remark-gfm";
import remarkMath from "remark-math";
import rehypeKatex from "rehype-katex";
import rehypeHighlight from "rehype-highlight";
import { Check, Copy } from "lucide-react";
import { useLocale } from "./locale";
import { copyText } from "./copyText";
import remarkDisplayMath from "./remarkDisplayMath";

function nodeText(node) {
  return node?.type === "text"
    ? node.value
    : (node?.children || []).map(nodeText).join("");
}

function CodeBlock({ node, children, ...props }) {
  const { t } = useLocale();
  const code = node.children.find((child) => child.tagName === "code");
  const language =
    code?.properties?.className
      ?.find((name) => name.startsWith("language-"))
      ?.slice(9) || "text";
  const [status, setStatus] = useState("");
  const timer = useRef(null);
  useEffect(() => () => clearTimeout(timer.current), []);
  async function copy() {
    try {
      await copyText(nodeText(code || node));
      setStatus("copied");
    } catch {
      setStatus("error");
    }
    clearTimeout(timer.current);
    timer.current = setTimeout(() => setStatus(""), 2000);
  }
  return (
    <div className="response-code-block">
      <div className="response-code-header">
        <span>{language}</span>
        <button type="button" onClick={copy} aria-label={t("Copy code")}>
          {status === "copied" ? <Check size={14} /> : <Copy size={14} />}
          <span aria-live="polite">
            {status === "copied"
              ? t("Copied!")
              : status === "error"
                ? t("Không copy được")
                : t("Copy code")}
          </span>
        </button>
      </div>
      <pre {...props} tabIndex={0}>
        {children}
      </pre>
    </div>
  );
}

function AnswerTable({ node, ...props }) {
  const { t } = useLocale();
  return (
    <div
      className="response-table-scroll"
      role="region"
      aria-label={t("Bảng trong câu trả lời")}
      tabIndex={0}
    >
      <table {...props} />
    </div>
  );
}

const components = {
  pre: CodeBlock,
  table: AnswerTable,
  a: ({ node, ...props }) => (
    <a {...props} target="_blank" rel="noopener noreferrer" />
  ),
};
const readOnlyComponents = {
  ...components,
  pre: ({ node, ...props }) => <pre {...props} tabIndex={0} />,
};
const remarkPlugins = [remarkGfm, remarkMath, remarkDisplayMath];
const rehypePlugins = [
  [rehypeKatex, { strict: false, throwOnError: false, trust: false }],
  [rehypeHighlight, { detect: false, ignoreMissing: true }],
];

export default React.memo(function MarkdownResponse({ text, readOnly = false }) {
  return (
    <div className="markdown response-markdown">
      <Markdown
        remarkPlugins={remarkPlugins}
        rehypePlugins={rehypePlugins}
        components={readOnly ? readOnlyComponents : components}
      >
        {text || ""}
      </Markdown>
    </div>
  );
});
