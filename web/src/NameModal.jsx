import { useLocale } from "./locale";
import React, { useEffect, useId, useRef, useState } from "react";
import { X } from "lucide-react";

export default function NameModal({ heading, label, initialTitle, submitLabel = "Lưu tên", maxLength = 200, save, close }) {
  const { t } = useLocale();
  const headingId = useId();
  const [title, setTitle] = useState(initialTitle);
  const [busy, setBusy] = useState(false), [error, setError] = useState("");
  const input = useRef(null), submitting = useRef(false);
  useEffect(() => { input.current?.focus(); input.current?.select(); }, []);
  async function submit(event) {
    event.preventDefault();
    if (!title.trim() || submitting.current) return;
    submitting.current = true; setBusy(true); setError("");
    try { await save(title.trim()); close(); }
    catch (e) { setError(e.message); }
    finally { submitting.current = false; setBusy(false); }
  }
  return <div className="modal-backdrop">
    <form className="modal" role="dialog" aria-modal="true" aria-labelledby={headingId}
      onSubmit={submit} onKeyDown={(e) => { if (e.key === "Escape" && !busy) { e.stopPropagation(); close(); } }}>
      <div className="modal-head">
        <h2 id={headingId}>{heading}</h2>
        <button type="button" onClick={close} disabled={busy} aria-label={t("Đóng đặt tên")}><X size={18} /></button>
      </div>
      <div className="modal-body">
        <label className="field"><span>{label}</span>
          <input ref={input} value={title} maxLength={maxLength} required disabled={busy}
            onChange={(e) => setTitle(e.target.value)} />
        </label>
        {error && <p className="alert" role="alert">{t(error)}</p>}
      </div>
      <div className="modal-foot">
        <button type="button" onClick={close} disabled={busy}>{t("Hủy")}</button>
        <button type="submit" className="primary" disabled={busy || !title.trim()}>
          {busy ? t("Đang lưu…") : t(submitLabel)}
        </button>
      </div>
    </form>
  </div>;
}
