import React, { useEffect, useState } from "react";
import { createRoot } from "react-dom/client";
import { BookOpen } from "lucide-react";
import MarkdownResponse from "./MarkdownResponse";
import { LocaleProvider, useLocale } from "./locale";
import { GuestActionForm, GuestDevice, GuestOpenAnswer, useShareInteraction } from "./ShareInteraction";
import "katex/dist/katex.min.css";
import "./response-markdown.css";
import "./share-reader.css";

const sections = [
  ["transcript", "Transcript"], ["chat", "Chat"], ["research", "Nghiên cứu theo nhánh"],
  ["summary", "Summary"], ["translation", "Translation"], ["vocab", "Vocabulary"],
  ["realtime", "Chat realtime"],
];
const sharePath = window.location.pathname.replace(/\/$/, "");
const pollMs = 2500;

function Attachments({ files = [] }) {
  if (!files.length) return null;
  return <ul className="share-files">
    {files.map(file => {
      const url = `${sharePath}/files/${file.path}`;
      return <li key={file.path}>
        <a href={url} target="_blank" rel="noopener noreferrer">
          {file.type.startsWith("image/") && <img src={url} alt="" loading="lazy" />}
          {file.name}
        </a>
      </li>;
    })}
  </ul>;
}

function Research({ data, controls }) {
  const { t } = useLocale();
  const parents = new Map(data.map(node => [node.id, node]));
  return <div className="share-stack">
    {data.map(node => <details className="share-card share-branch" key={node.id}>
      <summary>{node.parent_id && <small>{parents.get(node.parent_id)?.title}</small>}{node.title}</summary>
      <p className="share-source">{node.question}</p>
      {node.excerpt && <blockquote>{node.excerpt}</blockquote>}
      <Attachments files={node.files} />
      {node.text ? <MarkdownResponse text={node.text} readOnly /> : <p>{t("Chưa có câu trả lời đã lưu.")}</p>}
      {controls && node.can_open && <GuestOpenAnswer controls={controls} source="node" targetId={node.id} />}
      {controls && node.can_branch && <details className="share-branch-action">
        <summary>{t("Tạo nhánh con")}</summary>
        <GuestActionForm kind="research" controls={controls} targetId={node.id} />
      </details>}
    </details>)}
  </div>;
}

function Reading({ section, data, controls }) {
  const { t, language } = useLocale();
  if (!data?.length) return <p className="share-empty">{t("Chưa có nội dung đã lưu.")}</p>;
  if (section === "transcript") return <div className="share-card"><pre className="share-transcript">{data}</pre></div>;
  if (section === "research") return <Research data={data} controls={controls} />;
  if (section === "vocab") return <div className="share-vocabulary">
    {data.map((word, index) => <article className="share-card" key={index}>
      <h2>{word.word}</h2>
      <small>{[word.phonetic, word.part_of_speech].filter(Boolean).join(" · ")}</small>
      <p><strong>{word.translation}</strong></p><p>{word.meaning}</p>
      {word.sentence && <blockquote>{word.sentence}{word.context_translation && <small>{word.context_translation}</small>}</blockquote>}
    </article>)}
  </div>;
  return <div className="share-stack">
    {data.map(entry => <article className="share-card" key={entry.id}>
      <header className="share-entry-meta">
        <span>{entry.author ? t(entry.author) : entry.kind === "summary" ? t("Summary") : entry.kind === "actions" ? t("Gợi ý hành động") : entry.target_lang}</span>
        {entry.time && <time dateTime={entry.time}>{new Date(entry.time).toLocaleString(language)}</time>}
      </header>
      {(entry.question || entry.source) && <p className="share-source">{entry.question || entry.source}</p>}
      {entry.actions && <ul>{entry.actions.map((action, i) => <li key={i}>{action}</li>)}</ul>}
      {entry.role === "user" || section === "translation" ? <p className="share-source">{entry.text}</p> :
        entry.text && <MarkdownResponse text={entry.text} readOnly />}
      <Attachments files={entry.files} />
      {controls && entry.can_open && <GuestOpenAnswer controls={controls}
        source={section === "realtime" ? "event" : "message"} targetId={entry.id} />}
    </article>)}
  </div>;
}

function Reader() {
  const { t, setLanguage } = useLocale();
  const [section, setSection] = useState("transcript");
  const [view, setView] = useState(null);
  const [issue, setIssue] = useState("");
  const controls = useShareInteraction(sharePath, view?.mode);
  const interactive = view?.mode === "interactive";
  const approved = interactive && controls.device?.status === "approved";

  useEffect(() => {
    const controller = new AbortController();
    let etag = "";
    let timer;

    async function update() {
      try {
        const headers = etag ? { "If-None-Match": etag } : undefined;
        const response = await fetch(`${sharePath}/content/${section}`, { headers, signal: controller.signal });
        if (response.status === 404 || response.status === 403) {
          setView(null);
          setIssue("Liên kết chia sẻ đã hết hạn hoặc đã bị thu hồi.");
          return;
        }
        if (response.status !== 304) {
          if (!response.ok) throw new Error("Share is unavailable");
          const value = await response.json();
          if (controller.signal.aborted) return;
          etag = response.headers.get("ETag") || "";
          setLanguage(value.language);
          setView({ ...value, section });
        }
        setIssue("");
      } catch {
        if (controller.signal.aborted) return;
        etag = "";
        setView(null);
        setIssue("Mất kết nối với máy chia sẻ. Đang thử lại…");
      }
      if (!controller.signal.aborted) timer = setTimeout(update, pollMs);
    }

    setIssue("");
    update();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [section, setLanguage]);

  useEffect(() => { document.title = view?.title ? `${view.title} · Real-time Caption` : "Real-time Caption"; }, [view?.title]);

  return <div className="share-page">
    <header className="share-header">
      <div className="share-header-title">
        <BookOpen size={22} aria-hidden="true" />
        <h1>{view?.title || "Real-time Caption"}</h1>
        <span>{t(interactive ? "Chia sẻ tương tác" : "Chỉ đọc")}</span>
      </div>
      {view && <nav className="share-tabs" aria-label={t("Nội dung chia sẻ")}>
        {sections.map(([id, title]) => <button key={id} type="button" aria-current={id === section ? "page" : undefined}
          onClick={() => { setSection(id); window.scrollTo(0, 0); }}>{t(title)}</button>)}
      </nav>}
    </header>
    <main className="share-reading">
      {interactive && <GuestDevice controls={controls} />}
      {approved && ["chat", "summary", "vocab"].includes(section) && <div className="share-card share-interaction">
        <GuestActionForm key={section} kind={section} controls={controls} />
      </div>}
      {issue ? <p className="share-empty" role="status">{t(issue)}</p> : view?.section === section ?
        <Reading section={section} data={view.data} controls={approved ? controls : null} /> :
        <p className="share-empty" role="status">{t("Đang tải nội dung chia sẻ…")}</p>}
    </main>
  </div>;
}

createRoot(document.getElementById("root")).render(<LocaleProvider><Reader /></LocaleProvider>);
