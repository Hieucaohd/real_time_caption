import React, { useEffect, useId, useRef, useState } from "react";
import { ArchiveRestore, X } from "lucide-react";

export default function ArchivedConversations({ conversations, pending, restore, close, open }) {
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
        <h2 id={heading}>Hội thoại đã lưu trữ</h2>
        <button ref={dismiss} type="button" aria-label="Đóng mục lưu trữ" onClick={close}><X size={18} /></button>
      </div>
      <div className="modal-body">
        {error && <p className="alert" role="alert">{error}</p>}
        {conversations.length === 0 ? <p className="muted">Chưa có hội thoại đã lưu trữ.</p> :
          <ul className="archived-conversations">
            {conversations.map(({ id, title }) => <li key={id}>
              <button className="archive-title" type="button" onClick={() => open(id)}>{title}</button>
              <button type="button" disabled={!!pending} aria-label={`Khôi phục ${title}`} onClick={() => restoreConversation(id)}>
                <ArchiveRestore size={16} />{pending === id ? "Đang khôi phục…" : "Khôi phục"}
              </button>
            </li>)}
          </ul>}
      </div>
    </section>
  </div>;
}
