import { useEffect, useRef, useState } from "react";
import { Save, X } from "lucide-react";
import { useLocale } from "./locale";
import FormulaButton from "./FormulaButton";

export default function ManualBranchComposer({ draft, post, base, close, prepareAI, currentApi, created }) {
  const { t } = useLocale();
  const [manual, setManual] = useState(!prepareAI);
  const [wantsChatGPT, setWantsChatGPT] = useState(false);
  const switchToChatGPT = !!currentApi && wantsChatGPT;
  const [question, setQuestion] = useState(draft.question);
  const [answer, setAnswer] = useState("");
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const submitting = useRef(false);
  const initialControl = useRef(null);
  const answerInput = useRef(null);

  useEffect(() => { initialControl.current?.focus({ preventScroll: true }); }, [manual]);

  async function submit(event) {
    event.preventDefault();
    if (!manual || submitting.current || !question.trim() || !answer.trim()) return;
    submitting.current = true;
    setSaving(true);
    setError("");
    let node;
    try {
      node = await post(`${base}/${draft.parent.id}/manual-child`, {
        question, answer, title, excerpt: draft.excerpt, parent_reading_mark: draft.parent_reading_mark,
      });
    } catch (err) {
      setError(err.message);
    } finally {
      submitting.current = false;
      setSaving(false);
    }
    if (node) created();
  }

  return <div className="modal-backdrop">
    <form className={`modal branch-composer ${manual ? "manual-branch-composer" : "branch-mode-picker"}`}
      role="dialog" aria-modal="true" aria-labelledby="manual-branch-title" onSubmit={submit}
      onKeyDown={event => { if (event.key === "Escape" && !submitting.current) { event.stopPropagation(); close(); } }}>
      <div className="modal-head">
        <h2 id="manual-branch-title">{t("Tạo nhánh con")}</h2>
        <button type="button" aria-label={t("Đóng tạo nhánh")} onClick={close} disabled={saving}><X size={18} /></button>
      </div>
      <div className="modal-body">
        <p className="muted">{t("Node cha:")} {draft.parent.title}</p>
        {!manual && currentApi && <label className="field">
          <span>{t("Cách gửi câu hỏi")}</span>
          <select value={switchToChatGPT ? "chatgpt" : "current"} onChange={event => setWantsChatGPT(event.target.value === "chatgpt")}>
            <option value="current">{currentApi}</option>
            <option value="chatgpt">{t("Tab ChatGPT trên Chrome")}</option>
          </select>
        </label>}
        {!manual && switchToChatGPT && <small className="muted">
          {t("Khi tiếp tục bằng AI, tab Nghiên cứu theo nhánh sẽ dùng ChatGPT cho cuộc hội thoại này.")}
        </small>}
        {!manual && <div className="branch-mode-buttons">
          <button type="button" onClick={() => prepareAI(switchToChatGPT)}>{t("Gửi câu hỏi bằng AI")}</button>
          <button type="button" ref={initialControl} onClick={() => setManual(true)}>{t("Dán câu hỏi và câu trả lời")}</button>
        </div>}
        {manual && <>
          {draft.excerpt && <details className="research-excerpt">
            <summary>{t("Đoạn đã chọn từ node cha")}</summary><blockquote>{draft.excerpt}</blockquote>
          </details>}
          <label className="field"><span>{t("Tên node con")}</span>
            <input value={title} maxLength={100} placeholder={t("Để trống để dùng câu hỏi làm tên")}
              onChange={event => setTitle(event.target.value)} disabled={saving} />
          </label>
          <div className="field">
            <div className="formula-caption"><span>{t("Câu hỏi")}</span>
              <FormulaButton inputRef={initialControl} onChange={setQuestion} disabled={saving} label={t("Công thức cho câu hỏi")} />
            </div>
            <textarea aria-label={t("Câu hỏi")} rows={3} ref={initialControl} value={question} required maxLength={20000}
              onChange={event => setQuestion(event.target.value)} disabled={saving} />
          </div>
          <div className="field">
            <div className="formula-caption"><span>{t("Câu trả lời")}</span>
              <FormulaButton inputRef={answerInput} onChange={setAnswer} disabled={saving} label={t("Công thức cho câu trả lời")} />
            </div>
            <textarea aria-label={t("Câu trả lời")} rows={8} ref={answerInput} value={answer} required maxLength={1000000}
              placeholder={t("Dán câu trả lời, có thể dùng Markdown và công thức LaTeX.")}
              onChange={event => setAnswer(event.target.value)} disabled={saving} />
          </div>
        </>}
        {error && <p className="alert" role="alert">{t(error)}</p>}
      </div>
      {manual && <div className="modal-foot">
        <button type="submit" className="primary" disabled={saving || !question.trim() || !answer.trim()}>
          <Save size={16} />{t(saving ? "Đang lưu…" : "Lưu node")}
        </button>
      </div>}
    </form>
  </div>;
}
