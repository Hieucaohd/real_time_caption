import { useLocale } from "./locale";
import React, { useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import "./question-scroll.css";

export default function QuestionScroll({ questions, scrollRef, onJump, children }) {
  const { t } = useLocale();
  const [preview, setPreview] = useState(null);
  const tooltip = useRef(null);
  const tooltipId = useId();

  useLayoutEffect(() => {
    if (!preview || !tooltip.current) return;
    function place() {
      const rect = preview.element.getBoundingClientRect();
      const element = tooltip.current;
      element.style.right = `${window.innerWidth - rect.left + 6}px`;
      element.style.maxWidth = `${Math.min(340, rect.left - 14)}px`;
      element.style.top = `${Math.max(8, Math.min(rect.top + (rect.height - element.offsetHeight) / 2,
        window.innerHeight - element.offsetHeight - 8))}px`;
    }
    place();
    window.addEventListener("resize", place);
    return () => window.removeEventListener("resize", place);
  }, [preview]);

  function jump(id) {
    const scrollport = scrollRef.current;
    const target = scrollport?.querySelector(`[data-question-id="${CSS.escape(String(id))}"]`);
    if (!target) return;
    onJump();
    setPreview(null);
    scrollport.scrollTo({
      top: scrollport.scrollTop + target.getBoundingClientRect().top - scrollport.getBoundingClientRect().top - 10,
      behavior: window.matchMedia("(prefers-reduced-motion: reduce)").matches ? "instant" : "smooth",
    });
  }

  return <div className="question-scroll">
    <div className="chat-scroll scroll" ref={scrollRef}>{children}</div>
    {!!questions.length && <div className="question-rail" role="group" aria-label={t("Đi tới câu hỏi")}
      onScroll={() => setPreview(null)}>
      <div className="question-rail-track">
        {questions.map(({ id, text }, index) => {
          const label = text?.trim() || t("Câu hỏi không có nội dung văn bản");
          const show = event => setPreview({ id, text: label, element: event.currentTarget });
          return <button key={id} type="button" className="question-marker"
            aria-label={t("Câu hỏi {value1}: {label}", { value1: index + 1, label: label })} aria-describedby={preview?.id === id ? tooltipId : undefined}
            onMouseEnter={show} onMouseLeave={() => setPreview(null)} onFocus={show} onBlur={() => setPreview(null)}
            onKeyDown={event => { if (event.key === "Escape") setPreview(null); }} onClick={() => jump(id)} />;
        })}
      </div>
    </div>}
    {preview && !!questions.length && createPortal(<div ref={tooltip} id={tooltipId} className="question-preview" role="tooltip">
      <span>{preview.text}</span>
    </div>, document.body)}
  </div>;
}
