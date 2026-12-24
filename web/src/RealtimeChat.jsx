import { useLocale } from "./locale";
import React, { useEffect, useId, useLayoutEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Camera, ChevronDown, CircleAlert, Copy, GitBranch, History, Info, Lightbulb, Paperclip, Play, RefreshCw, Save, Send, Square, ArrowUp, ArrowDown, PanelTop } from "lucide-react";
import ChatOptions from "./ChatOptions";
import PromptModal from "./PromptModal";
import RealtimePrompts from "./RealtimePrompts";
import AttachmentList from "./AttachmentList";
import ResponseSource from "./ResponseSource";
import QuestionScroll from "./QuestionScroll";
import ReadingComposer from "./ReadingComposer";
import FormulaButton from "./FormulaButton";
import QuestionText from "./QuestionText";
import usePeekPanel from "./usePeekPanel";
import { FreeAttachmentNotice, SignedOutNotice } from "./ChatGPTProfile";
import { apiProviderInfo } from "./llmProviders";
import Md from "./MarkdownResponse";
import { copyText } from "./copyText";
import "./realtime-chat.css";

const stamp = (value, language) => new Date(value).toLocaleTimeString(language === "en" ? "en-GB" : "vi-VN",
  { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const attachments = files => (files || []).map(path => ({ path, name: path.split(/[\\/]/).at(-1) }));

export default function RealtimeChat({ cid, api, post, prompts, refreshPrompts, popup = false, renderPopupControls, chatgptEnabled = true, providerSettingsReady = true, llmProvider, readingFocus = false, openSettings, onBranch, advancedSettings, settingsSlot, settingsOnly = false }) {
  const { language, t } = useLocale();
  const [state, setState] = useState(null), [config, setConfig] = useState(null);
  const [busy, setBusy] = useState(false), [uploading, setUploading] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [retryRequests, setRetryRequests] = useState({});
  const [message, setMessage] = useState(""), [files, setFiles] = useState([]);
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [followChat, setFollowChat] = useState(true), [followSummary, setFollowSummary] = useState(true);
  const [older, setOlder] = useState([]), [moreHistory, setMoreHistory] = useState(true);
  const suggestions = usePeekPanel(true);
  const suggestionsId = useId();
  const statusId = useId();
  const initialized = useRef(false), sending = useRef(false), alive = useRef(true);
  const input = useRef(null), fileInput = useRef(null), chatScroll = useRef(null), summaryScroll = useRef(null);
  const base = `/conversations/${cid}/realtime-chat`;
  async function load() {
    const result = await api(base);
    if (!alive.current) return;
    setState(result);
    if (!initialized.current) {
      setFollowChat(result.config.chat_auto_scroll ?? result.auto_scroll ?? true);
      setFollowSummary(result.config.summary_auto_scroll ?? result.auto_scroll ?? true);
    }
    if (popup || !initialized.current) { initialized.current = true; setConfig(result.config); }
  }
  useEffect(() => {
    alive.current = true;
    let timer;
    const tick = async () => {
      try { await load(); } catch (e) { if (alive.current) setError(e.message); }
      if (alive.current) timer = setTimeout(tick, 1000);
    };
    tick();
    return () => { alive.current = false; clearTimeout(timer); };
  }, [cid]);
  const events = [...new Map([...older, ...(state?.events || [])].map(event => [event.id, event])).values()].sort((a, b) => a.id - b.id);
  const chat = events.filter(event => event.kind === "chat");
  const summaries = events.filter(event => event.kind === "summary" && event.status === "done");
  const latestChat = chat.at(-1), latestSummary = summaries.at(-1);
  const lastSuggestion = events.filter(event => event.kind === "actions" && event.status === "done").at(-1);
  const lanes = state?.lanes || {};
  const chatFailure = lanes.actions?.failures?.[0];
  const summaryFailure = lanes.summary?.failures?.[0];
  const retrying = Object.values(lanes).some(lane => lane.failures?.some(failure => failure.retrying));
  const chatPartial = lanes.actions?.kind === "chat" ? lanes.actions.partial : "";
  const summaryPartial = lanes.summary?.status === "working" ? lanes.summary.partial : "";
  const working = Object.values(lanes).some(lane => lane.status === "working");
  const active = !!state?.running || working || retrying || chat.some(e => e.status === "queued");
  const chatgptAllowed = chatgptEnabled && state?.chatgpt_allowed !== false;
  const apiProvider = apiProviderInfo(llmProvider ?? state?.llm_provider);
  const providerLabel = apiProvider?.label || "ChatGPT";
  const settingsLocked = !chatgptAllowed || busy || !!state?.settings_locked || active;
  const attachmentsAllowed = !apiProvider && chatgptAllowed && state?.attachments_allowed !== false;
  const actionsTabFull = state?.free_plan && (lanes.actions?.error_code === "chatgpt_tab_limit_reached"
    || lanes.actions?.failures?.some(failure => failure.error_code === "chatgpt_tab_limit_reached"));
  function answerSource(event) {
    const source = event?.response_source;
    return (source?.response_conversation_url || source?.response_position)
      ? <ResponseSource response={source} chatgptAllowed={state?.browser_allowed ?? chatgptAllowed} /> : null;
  }
  useEffect(() => { if (settingsLocked) setEditingPrompt(false); }, [settingsLocked]);
  useLayoutEffect(() => {
    if (followChat && chatScroll.current) chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
  }, [settingsOnly, followChat, latestChat?.id, latestChat?.answer, latestChat?.status, latestChat?.detail, chatPartial, lastSuggestion?.id, chatFailure?.id]);
  useLayoutEffect(() => {
    if (followSummary && summaryScroll.current) summaryScroll.current.scrollTop = summaryScroll.current.scrollHeight;
  }, [settingsOnly, followSummary, latestSummary?.id, latestSummary?.answer, summaryPartial, summaryFailure?.id]);
  useLayoutEffect(() => {
    const area = input.current;
    if (area) { area.style.height = "auto"; area.style.height = Math.min(area.scrollHeight, 180) + "px"; }
  }, [settingsOnly, message, !!config]);
  async function action(fn) {
    if (sending.current) return;
    sending.current = true; setBusy(true); setError(""); setNotice("");
    try { await fn(); await load(); }
    catch (e) { if (alive.current) setError(e.message); }
    finally { sending.current = false; if (alive.current) setBusy(false); }
  }
  async function retry(failure) {
    setRetryRequests(old => ({ ...old, [failure.id]: { pending: true } }));
    try {
      await post(`${base}/retry/${failure.kind}`, { failure_id: failure.id });
      await load();
      if (alive.current) setRetryRequests(old => {
        const next = { ...old };
        delete next[failure.id];
        return next;
      });
    } catch (e) {
      if (alive.current) setRetryRequests(old => ({ ...old, [failure.id]: { error: e.message } }));
    }
  }
  async function save(remember = true) {
    const saved = await api(base + (remember ? "/settings" : "/settings?remember=false"), {
      method: "PUT", body: remember ? { ...config, chat_auto_scroll: followChat, summary_auto_scroll: followSummary } : config,
    });
    setConfig(saved);
    if (remember) setNotice("Đã lưu cài đặt Chat realtime cho cuộc hội thoại này và các cuộc hội thoại mới.");
  }
  async function upload(selected) {
    if (!attachmentsAllowed) return;
    setUploading(true); setError("");
    try {
      for (const file of selected) {
        const body = new FormData(); body.append("file", file);
        const result = await post(`/conversations/${cid}/files?ai_tab=realtime`, body);
        if (alive.current) setFiles(old => [...old, { ...result, type: file.type }]);
      }
    } catch (e) { if (alive.current) setError(e.message); }
    finally { if (alive.current) setUploading(false); }
  }
  async function screenshot() {
    if (!attachmentsAllowed) return;
    let stream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({ video: true, audio: false });
      const video = document.createElement("video"); video.srcObject = stream; await video.play();
      const canvas = document.createElement("canvas"); canvas.width = video.videoWidth; canvas.height = video.videoHeight;
      canvas.getContext("2d").drawImage(video, 0, 0);
      const blob = await new Promise(resolve => canvas.toBlob(resolve, "image/png"));
      await upload([new File([blob], "screen.png", { type: "image/png" })]);
    } catch (e) { if (e.name !== "NotAllowedError") setError(e.message); }
    finally { stream?.getTracks().forEach(track => track.stop()); }
  }
  function send(actionId = "") {
    if (!chatgptAllowed || actionsTabFull || uploading || (!actionId && !message.trim())) return;
    action(async () => {
      if (!popup && !settingsLocked) await save(false);
      await post(base + "/messages", { message, action_id: actionId, files: attachmentsAllowed ? files.map(file => file.path) : [] });
      if (!actionId) setMessage("");
      setFiles([]); setNotice("");
    });
  }
  if (!config && settingsOnly) return settingsSlot && createPortal(
    <p className="rt-loading" role="status">{t(error || "Đang tải Chat realtime…")}</p>, settingsSlot);
  if (!config) return <div className="realtime-chat">
    <div className="rt-workspace rt-workspace-floating">
      <div className="rt-loading">{error || t("Đang tải Chat realtime…")}</div>
      {renderPopupControls && <div className="rt-floating-bar rt-loading-actions">
        <div className="rt-floating-actions">{renderPopupControls()}</div>
      </div>}
    </div>
  </div>;
  const followChatOption = <label className="toggle">
    <input type="checkbox" aria-label={t("Tự cuộn Chat")} checked={followChat} onChange={e => setFollowChat(e.target.checked)} />
    {t("Tự cuộn Chat")}
  </label>;
  const followSummaryOption = <label className="toggle">
    <input type="checkbox" aria-label={t("Tự cuộn Tóm tắt")} checked={followSummary} onChange={e => setFollowSummary(e.target.checked)} />
    {t("Tự cuộn Tóm tắt")}
  </label>;
  const sessionStatus = state.running ? t("Đang theo dõi · {interval} giây/lượt", { interval: config.interval }) : t("Đã dừng");
  const laneReports = [
    { key: "actions", title: "Gợi ý / hỏi đáp", failure: chatFailure, fallback: "Bấm Start để theo dõi cuộc trò chuyện" },
    { key: "summary", title: "Tóm tắt cuộc trò chuyện", failure: summaryFailure, fallback: "Tab riêng · cùng chu kỳ cập nhật" },
  ];
  const statusError = !!error || laneReports.some(({ key, failure }) => failure || lanes[key]?.status === "error");
  const StatusIcon = statusError ? CircleAlert : Info;
  const statusLabel = t("Trạng thái Chat realtime");
  const statusCaption = statusError ? t("Lỗi Chat realtime") : statusLabel;
  const historyLabel = t("Tải lịch sử trước");
  const popupLabel = t("Popup Chat realtime");
  const runLabel = t(active ? "Stop" : "Start");
  const historyButton = state.events.length === 200 && moreHistory && (
    <button type="button" className="rt-action-control" aria-label={historyLabel} title={historyLabel}
      disabled={busy} onClick={() => action(async () => {
        const result = await api(base + '/history?before=' + events[0].id);
        setOlder([...result, ...events]); setMoreHistory(result.length === 200);
      })}><History size={16} aria-hidden="true" /><span>{historyLabel}</span></button>
  );
  const runButton = (
    <button type="button" className={`rt-action-control ${active ? "danger" : "primary"}`}
      aria-label={runLabel} title={runLabel} disabled={busy || (!chatgptAllowed && !active)}
      onClick={() => action(async () => {
        if (active) await post(base + "/stop");
        else {
          // The popup always starts with the latest saved settings from the main UI.
          const current = popup ? (await api(base)).config : config;
          const result = await post(base + "/start", current); setConfig(result.config); setState(result);
        }
      })}>{active ? <Square size={16} aria-hidden="true" /> : <Play size={16} aria-hidden="true" />}<span>{runLabel}</span></button>
  );
  function verificationInstructions(key) {
    return <p>{t("Tab:")}{" "}{(key === "actions" ? state.config.selected_tab_title : state.config.summary_tab_title) || "ChatGPT"}{t(". Sau khi xác minh, bấm Thử lại ở cột này.")}</p>;
  }
  function laneErrors(key) {
    const failures = lanes[key]?.failures || [];
    if (!failures.length) return null;
    const requestsPending = failures.some(failure => failure.retrying || retryRequests[failure.id]?.pending);
    return <div className="rt-lane-errors">
      {failures.map(failure => {
        const pending = failure.retrying || retryRequests[failure.id]?.pending;
        const label = { actions: "Gợi ý hành động", chat: "Chat", summary: "Tóm tắt" }[failure.kind];
        return <div key={failure.id} className="rt-lane-error">
          <div role={pending ? "status" : "alert"}>
            <strong>{t(label)}</strong>
            <p>{pending ? t("Đang thử lại…") : t(failure.detail)}</p>
            {!pending && failure.error_code === "chatgpt_verification_required" && verificationInstructions(key)}
            {!pending && retryRequests[failure.id]?.error && <p>{t(retryRequests[failure.id].error)}</p>}
          </div>
          <button type="button" disabled={!chatgptAllowed || state.preparing || requestsPending}
            onClick={() => retry(failure)}><RefreshCw size={14} aria-hidden="true" />{t("Thử lại")}</button>
        </div>;
      })}
    </div>;
  }
  const suggestionsLabel = t("Gợi ý hành động");
  const suggestionsControl = <div className="rt-suggestions-control" ref={suggestions.root} {...suggestions.events}>
    <button type="button" className="rt-suggestions-trigger rt-action-control" ref={suggestions.trigger}
      aria-label={suggestionsLabel} title={suggestionsLabel} aria-expanded={suggestions.open}
      aria-controls={suggestionsId} onClick={suggestions.reveal}>
      <Lightbulb size={15} aria-hidden="true" />
      <strong>{suggestionsLabel}</strong>
      {state.actions.length > 0 && <span className="rt-suggestions-count" aria-hidden="true">{state.actions.length}</span>}
      <ChevronDown size={14} aria-hidden="true" />
    </button>
    <div id={suggestionsId} className="rt-suggestions-panel scroll" ref={suggestions.panel}
      role="group" aria-label={suggestionsLabel} hidden={!suggestions.open}>
      {state.actions.length ? <>
        <div className="rt-action-buttons">
          {state.actions.map(item => (
            <button type="button" key={item.id} title={item.prompt}
              disabled={!chatgptAllowed || actionsTabFull || busy || uploading}
              onClick={() => {
                suggestions.trigger.current?.focus({ preventScroll: true });
                suggestions.close();
                send(item.id);
              }}>
              {item.label}
            </button>
          ))}
        </div>
        {answerSource(lastSuggestion)}
      </> : <small className="muted">{t("Gợi ý sẽ xuất hiện khi")}{" "}{providerLabel}{" "}{t("nhận transcript mới.")}</small>}
    </div>
  </div>;
  const settingsPanel = settingsSlot && createPortal(<div className="rt-settings">
      {settingsOnly && (error || notice) && <p className="rt-notice" role="status">{t(error || notice)}</p>}
      <ChatOptions value={config} onChange={patch => setConfig(old => ({ ...old, ...patch }))}
        apiProvider={apiProvider}
        attachmentsAllowed={attachmentsAllowed}
        prompts={prompts} managedContext
        editPrompt={() => setEditingPrompt(true)} scope="realtime" disabled={settingsLocked}>
        <label className="field"><span>{t("Chu kỳ cập nhật (giây)")}</span><input aria-label={t("Chu kỳ Chat realtime")} type="number" min="5" max="3600"
          value={config.interval} onChange={e => setConfig(old => ({ ...old, interval: Number(e.target.value) }))} /></label>
      </ChatOptions>
      <RealtimePrompts config={config} onChange={patch => setConfig(old => ({ ...old, ...patch }))}
        api={api} post={post} disabled={settingsLocked} />
      <p className="muted rt-help">{apiProvider
        ? t("{label} nhận bản ghi và câu hỏi dưới dạng văn bản. Tóm tắt tiếp tục cập nhật trong khi bạn hỏi đáp.", { label: apiProvider.label })
        : t("Power Gợi ý áp dụng cho lượt lấy gợi ý. Power Hỏi đáp áp dụng khi bấm một gợi ý hoặc gửi câu hỏi. Tóm tắt chạy trên tab riêng và tiếp tục cập nhật khi bạn hỏi đáp.")}{" "}{t("Bấm Stop và chờ dừng xong để chỉnh cài đặt.")}</p>
      <fieldset className="options" aria-label={t("Cuộn tự động")}>
        {followChatOption}
        {followSummaryOption}
        <button type="button" disabled={settingsLocked} onClick={() => action(save)}><Save size={16} />{" "}{t("Lưu cài đặt")}</button>
      </fieldset>
      {advancedSettings?.(active || busy || !!state.settings_locked)}
    </div>, settingsSlot);
  const promptEditor = !popup && editingPrompt && <PromptModal kind="chat" selected={config.prompt} api={api} post={post} close={() => setEditingPrompt(false)}
    done={async name => { setConfig(old => ({ ...old, prompt: name })); setEditingPrompt(false); await refreshPrompts(); }} />;
  if (settingsOnly) return <>{settingsPanel}{promptEditor}</>;
  return <div className="realtime-chat">
    {providerSettingsReady && !chatgptAllowed && (apiProvider
      ? <p className="alert">{t("Lưu")}{" "}{apiProvider.credentials}{" "}{t("trong Settings để dùng Chat realtime.")}</p>
      : <SignedOutNotice openSettings={openSettings} />)}
    {settingsPanel}
    {notice && <p className="rt-notice" role="status">{t(notice)}</p>}
    <div className="rt-workspace rt-workspace-floating">
    <div className="rt-floating-bar">
      <div className="rt-suggestions">{suggestionsControl}</div>
      <div className="rt-floating-actions">
        {historyButton}
        {!popup && <button type="button" className="rt-action-control" aria-label={popupLabel} title={popupLabel}
          disabled={busy || !chatgptAllowed} onClick={() => action(() => post(`/conversations/${cid}/realtime-popup`))}>
          <PanelTop size={16} aria-hidden="true" /><span>{popupLabel}</span>
        </button>}
        {runButton}
        <button type="button" className={`rt-action-control${statusError ? " rt-status-error" : ""}`}
          aria-label={statusLabel} title={statusCaption} popoverTarget={statusId}>
          <StatusIcon size={17} aria-hidden="true" />
        </button>
        <section id={statusId} className="rt-status-panel scroll" popover="auto" aria-label={statusLabel}>
          <h3>{statusLabel}</h3>
          <p className="muted">{sessionStatus}</p>
          {error && <div className="rt-status-detail" role="alert">
            <p>{t(error)}</p>
            <button type="button" onClick={() => setError("")}>{t("Đóng")}</button>
          </div>}
          {laneReports.map(({ key, title, failure, fallback }) => {
            const failed = !!failure || lanes[key]?.status === "error";
            const verify = failed && !failure?.retrying &&
              (failure?.error_code ?? lanes[key]?.error_code) === "chatgpt_verification_required";
            return <div key={key} className="rt-status-detail" role={failed && !failure?.retrying ? "alert" : undefined}>
              <strong>{verify ? `${t("Cần xác minh ChatGPT —")} ` : ""}{t(title)}</strong>
              <p>{t(failure?.retrying ? "Đang thử lại…" : failure?.detail || lanes[key]?.detail || fallback)}</p>
              {verify && verificationInstructions(key)}
            </div>;
          })}
        </section>
        {renderPopupControls?.(<fieldset className="rt-popup-scroll-options">
          <legend>{t("Cuộn tự động")}</legend>
          {followChatOption}
          {followSummaryOption}
        </fieldset>)}
      </div>
    </div>
    <div className="rt-columns">
      <section className="rt-chat-column" aria-label={t("Hỏi đáp realtime")}>
        {laneErrors("actions")}
        <QuestionScroll scrollRef={chatScroll} questions={chat.map(event => ({ id: event.id, text: event.question }))}
          onJump={() => setFollowChat(false)}>
          {!chat.length && <p className="muted rt-empty">{t("Chọn một gợi ý hoặc nhập câu hỏi để trao đổi về cuộc trò chuyện.")}</p>}
          {chat.map(event => <React.Fragment key={event.id}>
            <article className="message user" data-question-id={event.id}><div className="message-meta">{t("Bạn ·")}{" "}{stamp(event.created_at, language)}</div><p className="user-text"><QuestionText text={event.question} /></p>
              <AttachmentList cid={cid} files={attachments(event.files)} /></article>
            <article className="message bot"><div className="message-meta">{apiProviderInfo(event.response_source?.llm?.provider)?.label ??
              (["queued", "working"].includes(event.status) ? providerLabel : "ChatGPT")}</div>
              {event.answer ? <Md text={event.markdown ?? event.answer} /> : <p className="muted">{t(event.detail) || (event.status === "queued" ? t("Đã xếp hàng…") : t("Đang chờ {providerLabel}…", { providerLabel }))}</p>}
              {answerSource(event)}
              {event.status === "done" && <div className="answer-actions">
                {onBranch && event.answer.trim() && <button disabled={busy} onClick={() => action(() => onBranch(event.id))}>
                  <GitBranch size={16} />{" "}{t("Nghiên cứu theo nhánh")}
                </button>}
                <button type="button" onClick={() => copyText(event.answer)
                  .then(() => setNotice("Đã copy câu trả lời"), e => setError(e.message))}><Copy size={14} />{" "}{t("Copy")}</button>
              </div>}
              {["error", "cancelled", "interrupted"].includes(event.status) && <button onClick={() => { setMessage(event.question); setFiles(attachments(event.files)); input.current?.focus(); }}>{t("Dùng lại câu hỏi")}</button>}
            </article>
          </React.Fragment>)}
          {chatPartial && <article className="message bot preview"><pre>{chatPartial}</pre></article>}
        </QuestionScroll>
        <ReadingComposer readingFocus={readingFocus} inputRef={input}>
          {attachmentsAllowed ? <AttachmentList cid={cid} files={files} disabled={busy || uploading}
            onRemove={file => setFiles(old => old.filter(item => item.path !== file.path))} /> :
            apiProvider ? <small className="muted">{apiProvider.label}{" "}{t("chỉ nhận văn bản.")}</small> : chatgptAllowed && <FreeAttachmentNotice />}
          <textarea ref={input} rows={1} aria-label={t("Câu hỏi Chat realtime")} placeholder={t("Nhập câu hỏi… Enter để gửi, Shift + Enter xuống dòng")}
            disabled={!chatgptAllowed}
            value={message} onChange={e => setMessage(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
            onPaste={e => { if (!attachmentsAllowed) return; const images = [...e.clipboardData.files].filter(file => file.type.startsWith("image/")); if (images.length) { e.preventDefault(); upload(images); } }} />
          <input type="file" multiple hidden ref={fileInput} disabled={!attachmentsAllowed} onChange={e => { upload([...e.target.files]); e.target.value = ""; }} />
          <div className="composer-actions"><div className="inline">
            <FormulaButton inputRef={input} onChange={setMessage} disabled={!chatgptAllowed} />
            <button disabled={uploading || !attachmentsAllowed} onClick={() => fileInput.current?.click()}><Paperclip size={16} />{" "}{t("Attach files")}</button>
            <button disabled={uploading || !attachmentsAllowed} onClick={screenshot}><Camera size={16} />{" "}{t("Screenshot")}</button>
            <button title={t("Lên đầu")} onClick={() => chatScroll.current?.scrollTo({ top: 0 })}><ArrowUp size={16} /></button>
            <button title={t("Xuống cuối")} onClick={() => chatScroll.current?.scrollTo({ top: chatScroll.current.scrollHeight })}><ArrowDown size={16} /></button>
          </div><button className="primary" disabled={!chatgptAllowed || actionsTabFull || busy || uploading || !message.trim()} onClick={() => send()}><Send size={16} />{" "}{t("Send")}</button></div>
        </ReadingComposer>
      </section>
      <section className="rt-summary-column" aria-label={t("Tóm tắt realtime")}>
        {laneErrors("summary")}
        <div className="rt-summaries scroll" ref={summaryScroll}>
          {!summaries.length && <p className="muted rt-empty">{t("Mỗi lượt thêm một bản tóm tắt phần mới. Nội dung được lưu vào cuộc hội thoại.")}</p>}
          {summaries.map(event => <article className="rt-summary" key={event.id}><time>{stamp(event.created_at, language)}</time><Md text={event.markdown ?? event.answer} />{answerSource(event)}</article>)}
          {summaryPartial && <article className="rt-summary preview"><pre className="partial">{summaryPartial}</pre></article>}
        </div>
      </section>
    </div>
    </div>
    {promptEditor}
  </div>;
}
