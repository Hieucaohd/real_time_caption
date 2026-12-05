import { useLocale } from "./locale";
import React, { useEffect, useRef, useState } from "react";
import { Bell, Check, CircleAlert, Clock, LoaderCircle, X } from "lucide-react";
import ToolbarPopover from "./ToolbarPopover";

const states = {
  queued: ["Đang chờ", Clock],
  working: ["Đang xử lý", LoaderCircle],
  done: ["Hoàn tất", Check],
  error: ["Có lỗi", CircleAlert],
  cancelled: ["Đã hủy", X],
  interrupted: ["Đã gián đoạn", CircleAlert],
};
const labels = {
  chat: ["Chat"],
  summary: ["Summary"],
  vocab: ["Vocabulary"],
  "voca-save": ["Vocabulary", "Lưu vào Voca"],
  translation: ["Translation"],
  "translation-test": ["Translation", "Thử phương thức dịch"],
  "translation-download": ["Translation"],
  research: ["Nghiên cứu theo nhánh"],
  "realtime-chat": ["Chat realtime"],
  "realtime-actions": ["Chat realtime", "Gợi ý hành động"],
  "realtime-summary": ["Chat realtime", "Summary"],
};
const inProgress = status => status === "queued" || status === "working";
const completed = status => ["done", "cancelled", "error", "interrupted"].includes(status);
const notificationKey = job => `${job.id}:${job.created_at || ""}:${job.status}`;

function JobNotice({ job, onCancel, onRetry, canRetry, preview = false }) {
  const { t } = useLocale();
  const [pending, setPending] = useState(false);
  const [status, Icon] = states[job.status] || [job.status, CircleAlert];
  const working = inProgress(job.status);
  const retryable = job.status === "error" || job.status === "cancelled";
  const jobLabels = labels[job.kind] || [job.kind];
  const interactive = !preview && !job.kind.startsWith("realtime-");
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
      <strong>{[...jobLabels, status].map(label => t(label)).join(" · ")}</strong>
      {(detail || result) && <small>{[t(detail), result].filter(Boolean).join(": ")}</small>}
    </div>
    {interactive && working && <button type="button" disabled={pending} onClick={() => run(onCancel)}>{pending ? t("Đang hủy…") : t("Hủy")}</button>}
    {interactive && retryable && <button type="button" disabled={pending || !canRetry(job)} onClick={() => run(onRetry)}>{pending ? t("Đang gửi…") : t("Thử lại")}</button>}
  </div>;
}

export default function JobNotifications({ jobs, realtimeJobs, ready, viewed, markViewed, activePanel, setActivePanel, ...actions }) {
  const { t } = useLocale();
  const [previews, setPreviews] = useState([]);
  const seen = useRef(null);
  const feed = [...jobs, ...realtimeJobs].filter(job => completed(job.status) || inProgress(job.status))
    .sort((a, b) => (a.created_at || "").localeCompare(b.created_at || ""));
  const finished = feed.filter(job => completed(job.status));
  const unread = finished.filter(job => !viewed.has(notificationKey(job)));
  const working = feed.some(job => inProgress(job.status));
  const currentPreview = previews[0];

  useEffect(() => {
    if (!ready) return;
    const previous = seen.current;
    const keys = previous || new Set();
    const fresh = finished.filter(job => !keys.has(notificationKey(job)));
    fresh.forEach(job => keys.add(notificationKey(job)));
    seen.current = keys;
    if (previous && fresh.length) setPreviews(queue => [...queue, ...fresh]);
  }, [finished, ready]);

  useEffect(() => {
    if (!currentPreview) return;
    const timeout = setTimeout(() => setPreviews(queue => queue.slice(1)), 2000);
    return () => clearTimeout(timeout);
  }, [currentPreview]);

  useEffect(() => {
    if (activePanel === "notifications" && unread.length) markViewed(unread.map(notificationKey));
  }, [activePanel, unread, markViewed]);

  return <ToolbarPopover name="notifications" label={t("Thông báo")} activePanel={activePanel} setActivePanel={setActivePanel}
    preview={currentPreview && <div className="job-notification-preview" role="status">
      <JobNotice job={currentPreview} preview />
    </div>}
    title={unread.length ? t("{length} thông báo chưa xem", { length: unread.length }) : working ? t("Đang xử lý tác vụ") : undefined}
    icon={<>
      <Bell size={17} aria-hidden="true" />
      {unread.length > 0 ? <span className="job-notification-badge">{unread.length > 99 ? t("99+") : unread.length}</span>
        : working && <span className="job-notification-running" aria-hidden="true" />}
    </>}>
    {feed.length ? <ul className="job-notification-list" aria-label={t("Tác vụ gần đây")}>
      {feed.reverse().map(job => <li key={job.id}><JobNotice job={job} {...actions} /></li>)}
    </ul> : <p className="muted job-notification-empty">{t("Chưa có thông báo.")}</p>}
  </ToolbarPopover>;
}
