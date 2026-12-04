import { useLocale } from "./locale";
import React, { useId } from "react";
import { MessageSquare } from "lucide-react";
import usePeekPanel from "./usePeekPanel";

export default function ReadingComposer({ readingFocus, inputRef, children }) {
  const { t } = useLocale();
  const peek = usePeekPanel(readingFocus);
  const panelId = useId();

  return <div className={readingFocus ? "reading-composer" : "reading-composer regular"} ref={peek.root} {...peek.events}>
    {readingFocus && <button type="button" className="reading-composer-trigger primary" ref={peek.trigger}
      aria-label={t("Mở ô nhập chat")} title={t("Mở ô nhập chat")} aria-controls={panelId} aria-expanded={peek.open}
      onClick={() => {
        peek.reveal();
        requestAnimationFrame(() => inputRef.current?.focus());
      }}><MessageSquare size={21} aria-hidden="true" /></button>}
    <div id={panelId} className="composer chat-composer" ref={peek.panel} hidden={readingFocus && !peek.open}>
      {children}
    </div>
  </div>;
}
