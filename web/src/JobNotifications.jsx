import React, { useEffect, useState } from "react";
import { Bell, Check, CircleAlert, Clock, LoaderCircle, X } from "lucide-react";
import ToolbarPopover from "./ToolbarPopover";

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
  const result = job.kind.startsWith("translation") && job.status === "done" ? job.result : "";

  async function run(action) {
    setPending(true);
    try { await action(job); }
    finally { setPending(false); }
  }

  return <div className={`job ${job.status}`}>
    <span className="job-status-icon" aria-hidden="true"><Icon size={16} /></span>
    <div>
      <strong>{labels[job.kind] || job.kind} · {status}</strong>
      {(detail || result) && <small>{[detail, result].filter(Boolean).join(": ")}</small>}
    </div>
    {working && <button type="button" disabled={pending} onClick={() => run(onCancel)}>{pending ? "Đang hủy…" : "Hủy"}</button>}
    {retryable && <button type="button" disabled={pending || !canRetry(job)} onClick={() => run(onRetry)}>{pending ? "Đang gửi…" : "Thử lại"}</button>}
  </div>;
}

export default function JobNotifications({ jobs, label, viewed, markViewed, activePanel, setActivePanel, ...actions }) {
  const unread = jobs.filter(job => !inProgress(job.status) && !viewed.has(job.id));
  const working = jobs.some(job => inProgress(job.status));

  useEffect(() => {
    if (activePanel === "notifications" && unread.length) markViewed(unread);
  }, [activePanel, unread, markViewed]);

  return <ToolbarPopover name="notifications" label={`Thông báo ${label}`} activePanel={activePanel} setActivePanel={setActivePanel}
    title={unread.length ? `${unread.length} thông báo chưa xem` : working ? "Đang xử lý tác vụ" : undefined}
    icon={<>
      <Bell size={17} aria-hidden="true" />
      {unread.length > 0 ? <span className="job-notification-badge">{unread.length > 99 ? "99+" : unread.length}</span>
        : working && <span className="job-notification-running" aria-hidden="true" />}
    </>}>
    {jobs.length ? <ul className="job-notification-list" aria-label="Tác vụ gần đây">
      {[...jobs].reverse().map(job => <li key={job.id}><JobNotice job={job} {...actions} /></li>)}
    </ul> : <p className="muted job-notification-empty">Chưa có thông báo.</p>}
  </ToolbarPopover>;
}
