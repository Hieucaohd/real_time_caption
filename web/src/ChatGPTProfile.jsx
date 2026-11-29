import React, { useEffect, useRef, useState } from "react";

const plans = [
  ["free", "Free"], ["go", "Go"], ["plus", "Plus"], ["pro", "Pro"],
  ["business", "Business"], ["enterprise", "Enterprise"], ["edu", "Edu"], ["other", "Khác"],
];

export function SignedOutNotice({ openSettings }) {
  return <p className="chatgpt-free-notice">Các thao tác ChatGPT đang tắt. Sau khi đăng nhập, bấm “Kiểm tra trên Chrome” trong{" "}
    {openSettings ? <button type="button" onClick={openSettings}>Mở cài đặt ChatGPT</button> : "Settings ở cửa sổ chính"}.
  </p>;
}

export function FreeAttachmentNotice({ setup = false }) {
  return <p className="chatgpt-free-notice">
    {setup
      ? "Với gói Free, app tắt đính kèm file, dán ảnh và chụp màn hình. Bạn vẫn có thể chat bằng văn bản theo hạn mức của ChatGPT."
      : "App đã tắt đính kèm file, dán ảnh và chụp màn hình cho gói Free. Bạn có thể đổi gói trong Settings."}
  </p>;
}

export function loginStatusLabel(status) {
  return { signed_in: "Đã đăng nhập", signed_out: "Chưa đăng nhập", unknown: "Chưa xác nhận được đăng nhập" }[status] || "Chưa kiểm tra";
}

export function ChatGPTPlanField({ plan, setPlan, disabled }) {
  return <label className="field">
    <span>Gói ChatGPT</span>
    <select value={plan} onChange={e => setPlan(e.target.value)} required disabled={disabled}>
      <option value="" disabled>Chọn gói…</option>
      {plans.map(([key, label]) => <option key={key} value={key}>{label}</option>)}
    </select>
  </label>;
}

export default function ChatGPTProfileDialog({ settings, setup, openSettings }) {
  const dialog = useRef(null);
  const [plan, setPlan] = useState(settings.chatgpt_plan || "");
  const [saving, setSaving] = useState(false), [error, setError] = useState("");
  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);
  async function submit(e) {
    e.preventDefault();
    if (saving || !plan) return;
    setSaving(true);
    setError("");
    try { await setup(plan); }
    catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  return <dialog ref={dialog} className="modal chatgpt-profile-dialog" aria-labelledby="chatgpt-profile-title" onCancel={e => e.preventDefault()}>
    <form onSubmit={submit}>
      <div className="modal-head"><h2 id="chatgpt-profile-title">Thiết lập ChatGPT</h2></div>
      <div className="modal-body">
        <ChatGPTPlanField plan={plan} setPlan={setPlan} disabled={saving} />
        <p className="muted">App sẽ kiểm tra trạng thái đăng nhập trên tab ChatGPT trong Chrome khi bạn bấm lưu.</p>
        {plan === "free" && <FreeAttachmentNotice setup />}
        {error && <p role="alert">{error}</p>}
      </div>
      <div className="modal-foot">
        <span role="status">{saving ? "Đang kiểm tra đăng nhập trên Chrome…" : "Có thể kiểm tra lại trong Settings."}</span>
        <button type="button" onClick={openSettings} disabled={saving}>Dùng OpenRouter</button>
        <button type="submit" className="primary" disabled={saving || !plan}>
          Lưu và tiếp tục
        </button>
      </div>
    </form>
  </dialog>;
}
