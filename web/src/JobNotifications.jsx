import { useLocale } from "./locale";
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
  translation: "Translation",
  "translation-test": "Thử phương thức dịch",
};
const inProgress = status => status === "queued" || status === "working";

function JobNotice({ job, onCancel, onRetry, canRetry }) {
  const { t } = useLocale();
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
      <strong>{t(labels[job.kind] || job.kind)} · {t(status)}</strong>
      {(detail || result) && <small>{[t(detail), result].filter(Boolean).join(": ")}</small>}
    </div>
    {working && <button type="button" disabled={pending} onClick={() => run(onCancel)}>{pending ? t("Đang hủy…") : t("Hủy")}</button>}
    {retryable && <button type="button" disabled={pending || !canRetry(job)} onClick={() => run(onRetry)}>{pending ? t("Đang gửi…") : t("Thử lại")}</button>}
  </div>;
}

export default function JobNotifications({ jobs, label, viewed, markViewed, activePanel, setActivePanel, ...actions }) {
  const { t } = useLocale();
  const unread = jobs.filter(job => !inProgress(job.status) && !viewed.has(job.id));
  const working = jobs.some(job => inProgress(job.status));

  useEffect(() => {
    if (activePanel === "notifications" && unread.length) markViewed(unread);
  }, [activePanel, unread, markViewed]);

  return <ToolbarPopover name="notifications" label={t("Thông báo {label}", { label: label })} activePanel={activePanel} setActivePanel={setActivePanel}
    title={unread.length ? t("{length} thông báo chưa xem", { length: unread.length }) : working ? t("Đang xử lý tác vụ") : undefined}
    icon={<>
      <Bell size={17} aria-hidden="true" />
      {unread.length > 0 ? <span className="job-notification-badge">{unread.length > 99 ? t("99+") : unread.length}</span>
        : working && <span className="job-notification-running" aria-hidden="true" />}
    </>}>
    {jobs.length ? <ul className="job-notification-list" aria-label={t("Tác vụ gần đây")}>
      {[...jobs].reverse().map(job => <li key={job.id}><JobNotice job={job} {...actions} /></li>)}
    </ul> : <p className="muted job-notification-empty">{t("Chưa có thông báo.")}</p>}
  </ToolbarPopover>;
}
