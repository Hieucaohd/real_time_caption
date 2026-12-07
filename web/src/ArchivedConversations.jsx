import { useLocale } from "./locale";
import React, { useEffect, useId, useRef, useState } from "react";
import { X } from "lucide-react";
import ConversationActions from "./ConversationActions";

export default function ArchivedConversations({ conversations, pending, restore, rename, openFolder, share, close, open }) {
  const { t } = useLocale();
  const heading = useId();
  const dismiss = useRef(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const previous = document.activeElement;
    dismiss.current?.focus();
    return () => previous?.focus();
  }, []);

  async function restoreConversation(id) {
    setError("");
    try { await restore(id); }
    catch (err) { setError(err.message); }
  }

  return <div className="modal-backdrop">
    <section className="modal" role="dialog" aria-modal="true" aria-labelledby={heading}
      onKeyDown={event => { if (event.key === "Escape") close(); }}>
      <div className="modal-head">
        <h2 id={heading}>{t("Hội thoại đã lưu trữ")}</h2>
        <button ref={dismiss} type="button" aria-label={t("Đóng mục lưu trữ")} onClick={close}><X size={18} /></button>
      </div>
      <div className="modal-body">
        {error && <p className="alert" role="alert">{t(error)}</p>}
        {conversations.length === 0 ? <p className="muted">{t("Chưa có hội thoại đã lưu trữ.")}</p> :
          <ul className="archived-conversations">
            {conversations.map(conversation => <li key={conversation.id}>
              <button className="archive-title" type="button" onClick={() => open(conversation.id)}>{conversation.title}</button>
              <ConversationActions conversation={conversation} archivePending={!!pending}
                onRename={rename} onArchive={item => restoreConversation(item.id)} onOpenFolder={openFolder} onShare={share} />
            </li>)}
          </ul>}
      </div>
    </section>
  </div>;
}
