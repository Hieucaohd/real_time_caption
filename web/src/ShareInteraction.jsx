import { useEffect, useState } from "react";
import { useLocale } from "./locale";

const taskLabels = {
  chat: "Hỏi đáp", summary: "Summary", vocab: "Vocabulary", research: "Tạo nhánh con", "open-chatgpt": "Mở trên ChatGPT",
};

export function useShareInteraction(path, mode) {
  const storageKey = `rtc-lan-device:${path}`;
  const [secret, setSecret] = useState(() => localStorage.getItem(storageKey) || "");
  const [device, setDevice] = useState(null);
  const [pending, setPending] = useState(false);
  const [message, setMessage] = useState("");
  const [revision, setRevision] = useState(0);

  async function request(endpoint, { body, auth, signal } = {}) {
    const headers = auth ? { "X-RTC-Device": auth } : {};
    if (body) Object.assign(headers, { "Content-Type": "application/json", "X-RTC-Share": "web" });
    const response = await fetch(`${path}/${endpoint}`, { method: body ? "POST" : "GET", headers,
      body: body ? JSON.stringify(body) : undefined, signal });
    const result = await response.json();
    if (!response.ok) {
      throw new Error(typeof result.detail === "string" ? result.detail : "Yêu cầu chưa được gửi tới máy chủ.");
    }
    return result;
  }

  useEffect(() => {
    if (mode !== "interactive" || !secret) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const value = await request("device", { auth: secret, signal: controller.signal });
        if (!controller.signal.aborted) setDevice(value);
      } catch {
        if (!controller.signal.aborted) setDevice(null);
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 1400);
    }
    poll();
    return () => { clearTimeout(timer); controller.abort(); };
  }, [mode, path, secret, revision]);

  async function register(name) {
    setPending(true);
    setMessage("");
    try {
      const value = await request("device", { body: { name } });
      localStorage.setItem(storageKey, value.secret);
      setSecret(value.secret);
      setDevice(value);
    } catch (err) {
      setMessage(err.message);
    } finally {
      setPending(false);
    }
  }

  async function send(body) {
    if (pending || device?.status !== "approved") return false;
    setPending(true);
    setMessage("");
    try {
      await request("actions", { body, auth: secret });
      setRevision(value => value + 1);
      return true;
    } catch (err) {
      setMessage(err.message);
      return false;
    } finally {
      setPending(false);
    }
  }

  return { device, pending, message, register, send };
}

export function GuestDevice({ controls }) {
  const { t } = useLocale();
  const { device, message, pending, register } = controls;
  const [name, setName] = useState("");
  return <section className="share-interaction share-card" aria-label={t("Thao tác trên máy chủ")}>
    {device?.status === "approved" ? <>
      <strong>{t("Thiết bị đã được duyệt")}</strong>
      {!!device.tasks.length && <details open>
        <summary>{t("Tiến độ yêu cầu")}</summary>
        <ul className="share-task-list" aria-live="polite">
          {[...device.tasks].reverse().map(task => <li key={task.id}>
            <strong>{t(taskLabels[task.kind])}</strong> · {t(task.message)}
          </li>)}
        </ul>
      </details>}
    </> : device?.status === "pending" ? <p role="status">
      {t("Đang chờ chủ máy duyệt thiết bị. Mã đối chiếu")} <strong>{device.code}</strong>
    </p> : <form onSubmit={event => { event.preventDefault(); register(name.trim()); }}>
      {device?.status === "revoked" && <p>{t("Quyền thao tác đã bị thu hồi.")}</p>}
      <label>{t("Tên thiết bị")}
        <input value={name} maxLength={60} required onChange={event => setName(event.target.value)} />
      </label>
      <button type="submit" disabled={!name.trim() || pending}>{t("Yêu cầu quyền thao tác")}</button>
    </form>}
    {message && <p role="alert">{t(message)}</p>}
  </section>;
}

export function GuestActionForm({ controls, kind, targetId }) {
  const { t } = useLocale();
  const [message, setMessage] = useState("");
  const [sentence, setSentence] = useState("");
  const [includeTranscript, setIncludeTranscript] = useState(false);
  const label = { chat: "Gửi câu hỏi", summary: "Tạo tóm tắt", vocab: "Tra từ vựng", research: "Tạo nhánh con" }[kind];
  async function submit(event) {
    event.preventDefault();
    if (await controls.send({ kind, message, sentence, include_transcript: includeTranscript, target_id: targetId })) {
      setMessage("");
      setSentence("");
    }
  }
  return <form className="share-action-form" onSubmit={submit}>
    {(kind === "chat" || kind === "research") && <label>{t("Câu hỏi")}
      <textarea rows="2" value={message} maxLength={20000} required onChange={event => setMessage(event.target.value)} />
    </label>}
    {kind === "chat" && <label className="share-inline-check">
      <input type="checkbox" checked={includeTranscript} onChange={event => setIncludeTranscript(event.target.checked)} />
      {t("Đính kèm bản ghi")}
    </label>}
    {kind === "vocab" && <>
      <label>{t("Từ hoặc cụm từ")}<input value={message} maxLength={20000} required onChange={event => setMessage(event.target.value)} /></label>
      <label>{t("Câu ví dụ (không bắt buộc)")}<input value={sentence} maxLength={2000} onChange={event => setSentence(event.target.value)} /></label>
    </>}
    <button type="submit" disabled={controls.pending || (kind !== "summary" && !message.trim())}>{t(label)}</button>
  </form>;
}

export function GuestOpenAnswer({ controls, source, targetId }) {
  const { t } = useLocale();
  return <button className="share-open-answer" type="button" disabled={controls.pending}
    onClick={() => controls.send({ kind: "open-chatgpt", source, target_id: String(targetId) })}>
    {t("Mở trên ChatGPT của máy chủ")}
  </button>;
}
