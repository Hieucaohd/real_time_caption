import React, { useEffect, useId, useRef, useState } from "react";
import { Bell, Check, CircleAlert, Clock, LoaderCircle, X } from "lucide-react";
import "./job-notifications.css";

const states = {
  queued: ["Đang chờ", Clock],
  working: ["Đang xử lý", LoaderCircle],
  done: ["Hoàn tất", Check],
  error: ["Có lỗi", CircleAlert],
  cancelled: ["Đã hủy", X],
};
const labels = {
  chat: "Chat",
  summary: "Summary",
  vocab: "Vocabulary",
  "voca-save": "Lưu vào Voca",
};
const inProgress = status => status === "queued" || status === "working";

function JobNotice({ job, onCancel, onRetry, canRetry }) {
  const [pending, setPending] = useState(false);
  const [status, Icon] = states[job.status] || [job.status, CircleAlert];
  const working = inProgress(job.status);
  const retryable = job.status === "error" || job.status === "cancelled";
  const detail = job.error || job.detail;

  async function run(action) {
    setPending(true);
    try { await action(job); }
    finally { setPending(false); }
  }

  return <div className={`job ${job.status}`}>
    <span className="job-status-icon" aria-hidden="true"><Icon size={16} /></span>
    <div>
      <strong>{labels[job.kind] || job.kind} · {status}</strong>
      {detail && <small>{detail}</small>}
    </div>
    {working && <button type="button" disabled={pending} onClick={() => run(onCancel)}>{pending ? "Đang hủy…" : "Hủy"}</button>}
    {retryable && <button type="button" disabled={pending || !canRetry(job)} onClick={() => run(onRetry)}>{pending ? "Đang gửi…" : "Thử lại"}</button>}
  </div>;
}

export default function JobNotifications({ jobs, label, viewed, markViewed, ...actions }) {
  const [open, setOpen] = useState(false);
  const host = useRef(null), trigger = useRef(null), panel = useRef(null);
  const panelId = useId();
  const unread = jobs.filter(job => !inProgress(job.status) && !viewed.has(job.id));
  const working = jobs.some(job => inProgress(job.status));

  useEffect(() => {
    if (open && unread.length) markViewed(unread);
  }, [open, unread, markViewed]);

  function close() {
    setOpen(false);
    trigger.current?.focus();
  }

  useEffect(() => {
    if (!open) return;
    panel.current?.focus();
    function dismiss(event) {
      if (!host.current?.contains(event.target)) setOpen(false);
    }
    function escape(event) {
      if (event.key === "Escape") close();
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [open]);

  return <div className="job-notifications" ref={host}>
    <button type="button" className="job-notification-trigger" ref={trigger} onClick={() => setOpen(value => !value)}
      aria-label={`Thông báo ${label}`} aria-expanded={open} aria-controls={open ? panelId : undefined}
      title={unread.length ? `${unread.length} thông báo chưa xem` : working ? "Đang xử lý tác vụ" : `Thông báo ${label}`}>
      <Bell size={17} aria-hidden="true" />
      {unread.length > 0 ? <span className="job-notification-badge">{unread.length > 99 ? "99+" : unread.length}</span>
        : working && <span className="job-notification-running" aria-hidden="true" />}
    </button>
    {open && <section className="job-notification-panel" role="dialog" aria-label={`Thông báo ${label}`} id={panelId} ref={panel} tabIndex={-1}>
      <div className="job-notification-heading">
        <h2>Thông báo <span>{label}</span></h2>
        <button type="button" onClick={close} aria-label="Đóng thông báo"><X size={16} /></button>
      </div>
      {jobs.length ? <ul className="job-notification-list" aria-label="Tác vụ gần đây">
        {[...jobs].reverse().map(job => <li key={job.id}><JobNotice job={job} {...actions} /></li>)}
      </ul> : <p className="muted job-notification-empty">Chưa có thông báo.</p>}
    </section>}
  </div>;
}
