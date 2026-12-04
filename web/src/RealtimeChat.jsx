import React, { useEffect, useLayoutEffect, useRef, useState } from "react";
import { Camera, Copy, GitBranch, MessageSquare, Paperclip, Play, Save, Send, Settings2, Square, ArrowUp, ArrowDown, PanelTop } from "lucide-react";
import ChatOptions from "./ChatOptions";
import PromptModal from "./PromptModal";
import RealtimePrompts from "./RealtimePrompts";
import AttachmentList from "./AttachmentList";
import ResponseSource from "./ResponseSource";
import QuestionScroll from "./QuestionScroll";
import ReadingComposer from "./ReadingComposer";
import { FreeAttachmentNotice, SignedOutNotice } from "./ChatGPTProfile";
import { apiProviderInfo } from "./llmProviders";
import Md from "./MarkdownResponse";
import "./realtime-chat.css";

const stamp = value => new Date(value).toLocaleTimeString("vi-VN", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const attachments = files => (files || []).map(path => ({ path, name: path.split(/[\\/]/).at(-1) }));
const powerLabel = power => ["Giữ nguyên", "Instant", "Medium", "High"][(power ?? -1) + 1];

export default function RealtimeChat({ cid, api, post, prompts, refreshPrompts, popup = false, chatgptEnabled = true, providerSettingsReady = true, llmProvider, readingFocus = false, openSettings, onBranch, advancedSettings }) {
  const [state, setState] = useState(null), [config, setConfig] = useState(null);
  const [busy, setBusy] = useState(false), [uploading, setUploading] = useState(false);
  const [error, setError] = useState(""), [notice, setNotice] = useState("");
  const [message, setMessage] = useState(""), [files, setFiles] = useState([]);
  const [editingPrompt, setEditingPrompt] = useState(false);
  const [followChat, setFollowChat] = useState(true), [followSummary, setFollowSummary] = useState(true);
  const [older, setOlder] = useState([]), [moreHistory, setMoreHistory] = useState(true);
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
  const chatPartial = lanes.actions?.kind === "chat" ? lanes.actions.partial : "";
  const summaryPartial = lanes.summary?.status === "working" ? lanes.summary.partial : "";
  const working = Object.values(lanes).some(lane => lane.status === "working");
  const active = !!state?.running || working || chat.some(e => e.status === "queued");
  const chatgptAllowed = chatgptEnabled && state?.chatgpt_allowed !== false;
  const apiProvider = apiProviderInfo(llmProvider ?? state?.llm_provider);
  const providerLabel = apiProvider?.label || "ChatGPT";
  const settingsLocked = !chatgptAllowed || busy || !!state?.settings_locked || active;
  const attachmentsAllowed = !apiProvider && chatgptAllowed && state?.attachments_allowed !== false;
  const actionsTabFull = state?.free_plan && lanes.actions?.error_code === "chatgpt_tab_limit_reached";
  function answerSource(event) {
    const source = event?.response_source;
    return (source?.response_conversation_url || source?.response_position)
      ? <ResponseSource response={source} chatgptAllowed={state?.browser_allowed ?? chatgptAllowed} /> : null;
  }
  useEffect(() => { if (settingsLocked) setEditingPrompt(false); }, [settingsLocked]);
  useLayoutEffect(() => {
    if (followChat && chatScroll.current) chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
  }, [followChat, latestChat?.id, latestChat?.answer, latestChat?.status, latestChat?.detail, chatPartial, lastSuggestion?.id]);
  useLayoutEffect(() => {
    if (followSummary && summaryScroll.current) summaryScroll.current.scrollTop = summaryScroll.current.scrollHeight;
  }, [followSummary, latestSummary?.id, latestSummary?.answer, summaryPartial]);
  useLayoutEffect(() => {
    const area = input.current;
    if (area) { area.style.height = "auto"; area.style.height = Math.min(area.scrollHeight, 180) + "px"; }
  }, [message, !!config]);
  async function action(fn) {
    if (sending.current) return;
    sending.current = true; setBusy(true); setError(""); setNotice("");
    try { await fn(); await load(); }
    catch (e) { if (alive.current) setError(e.message); }
    finally { sending.current = false; if (alive.current) setBusy(false); }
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
  if (!config) return <div className="rt-loading">{error || "Đang tải Chat realtime…"}</div>;
  return <div className="realtime-chat">
    {advancedSettings?.(active || busy || !!state.settings_locked)}
    <div className="rt-toolbar">
      <strong><MessageSquare size={17} /> Chat realtime</strong>
      <span className="muted">{state.running ? `Đang theo dõi · ${config.interval} giây/lượt` : "Đã dừng"}</span>
      {state.events.length === 200 && moreHistory && <button disabled={busy} onClick={() => action(async () => {
        const result = await api(base + '/history?before=' + events[0].id);
        setOlder([...result, ...events]); setMoreHistory(result.length === 200);
      })}>Tải lịch sử trước</button>}
      {!popup && <button disabled={busy || !chatgptAllowed} onClick={() => action(() => post(`/conversations/${cid}/realtime-popup`))}><PanelTop size={16} /> Popup Chat realtime</button>}
      {!popup && <button disabled={settingsLocked} onClick={() => action(save)}><Save size={16} /> Lưu cài đặt</button>}
      <button className={active ? "danger" : "primary"} disabled={busy || (!chatgptAllowed && !active)} onClick={() => action(async () => {
        if (active) await post(base + "/stop");
        else {
          // The popup always starts with the latest saved settings from the main UI.
          const current = popup ? (await api(base)).config : config;
          const result = await post(base + "/start", current); setConfig(result.config); setState(result);
        }
      })}>{active ? <Square size={16} /> : <Play size={16} />}{active ? "Stop" : "Start"}</button>
    </div>
    {providerSettingsReady && !chatgptAllowed && (apiProvider
      ? <p className="alert">Lưu {apiProvider.credentials} trong Settings để dùng Chat realtime.</p>
      : <SignedOutNotice openSettings={openSettings} />)}
    {!popup && <details className="chat-settings">
      <summary><Settings2 size={14} /><strong>Tùy chọn Chat realtime</strong><span>{apiProvider
        ? apiProvider.label + " · " + (state.llm_model || state.openrouter_model)
        : `Gợi ý ${powerLabel(config.power)} · Hỏi đáp ${powerLabel(config.reply_power)} · Tóm tắt ${powerLabel(config.summary_power)}`} · {config.interval} giây/lượt</span></summary>
      <ChatOptions value={config} onChange={patch => setConfig(old => ({ ...old, ...patch }))}
        apiProvider={apiProvider}
        attachmentsAllowed={attachmentsAllowed}
        prompts={prompts} managedContext
        editPrompt={() => setEditingPrompt(true)} scope="realtime" disabled={settingsLocked}>
        <label className="field"><span>Chu kỳ cập nhật (giây)</span><input aria-label="Chu kỳ Chat realtime" type="number" min="5" max="3600"
          value={config.interval} onChange={e => setConfig(old => ({ ...old, interval: Number(e.target.value) }))} /></label>
      </ChatOptions>
      <RealtimePrompts config={config} onChange={patch => setConfig(old => ({ ...old, ...patch }))}
        api={api} post={post} disabled={settingsLocked} />
      <p className="muted rt-help">{apiProvider
        ? `${apiProvider.label} nhận bản ghi và câu hỏi dưới dạng văn bản. Tóm tắt tiếp tục cập nhật trong khi bạn hỏi đáp.`
        : "Power Gợi ý áp dụng cho lượt lấy gợi ý. Power Hỏi đáp áp dụng khi bấm một gợi ý hoặc gửi câu hỏi. Tóm tắt chạy trên tab riêng và tiếp tục cập nhật khi bạn hỏi đáp."} Bấm Stop và chờ dừng xong để chỉnh cài đặt.</p>
    </details>}
    {error && <div className="rt-error" role="alert">{error}<button onClick={() => setError("")}>Đóng</button></div>}
    {Object.entries(lanes).filter(([, lane]) => lane.status === "error" && lane.error_code === "chatgpt_verification_required").map(([key, lane]) => (
      <div className="rt-error" role="alert" key={key}>
        <div><strong>Cần xác minh ChatGPT — {key === "actions" ? "Gợi ý / hỏi đáp" : "Tóm tắt"}</strong>
          <p>{lane.detail}</p>
          <p>Tab: {(key === "actions" ? config.selected_tab_title : config.summary_tab_title) || "ChatGPT"}. Sau khi xác minh, bấm Stop rồi Start để tiếp tục theo dõi.</p>
        </div>
      </div>
    ))}
    {notice && <p className="rt-notice" role="status">{notice}</p>}
    <div className="rt-columns">
      <section className="rt-chat-column" aria-label="Hỏi đáp realtime">
        <div className="rt-suggestions">
          <div className="rt-lane-status">
            <strong>Gợi ý hành động</strong><small>{lanes.actions?.detail || "Bấm Start để theo dõi cuộc trò chuyện"}</small>
            <label className="toggle"><input type="checkbox" aria-label="Tự cuộn Chat" checked={followChat}
              onChange={e => setFollowChat(e.target.checked)} />Tự cuộn</label>
          </div>
          <div className="rt-action-buttons">{state.actions.map(item => <button key={item.id} title={item.prompt} disabled={!chatgptAllowed || actionsTabFull || busy || uploading} onClick={() => send(item.id)}>{item.label}</button>)}</div>
          {state.actions.length > 0 && answerSource(lastSuggestion)}
          {!state.actions.length && <small className="muted">Gợi ý sẽ xuất hiện khi {providerLabel} nhận transcript mới.</small>}
        </div>
        <QuestionScroll scrollRef={chatScroll} questions={chat.map(event => ({ id: event.id, text: event.question }))}
          onJump={() => setFollowChat(false)}>
          {!chat.length && <p className="muted rt-empty">Chọn một gợi ý hoặc nhập câu hỏi để trao đổi về cuộc trò chuyện.</p>}
          {chat.map(event => <React.Fragment key={event.id}>
            <article className="message user" data-question-id={event.id}><div className="message-meta">Bạn · {stamp(event.created_at)}</div><p className="user-text">{event.question}</p>
              <AttachmentList cid={cid} files={attachments(event.files)} /></article>
            <article className="message bot"><div className="message-meta">{apiProviderInfo(event.response_source?.llm?.provider)?.label ??
              (["queued", "working"].includes(event.status) ? providerLabel : "ChatGPT")}</div>
              {event.answer ? <Md text={event.markdown ?? event.answer} /> : <p className="muted">{event.detail || (event.status === "queued" ? "Đã xếp hàng…" : `Đang chờ ${providerLabel}…`)}</p>}
              {answerSource(event)}
              {event.status === "done" && <div className="answer-actions">
                {onBranch && event.answer.trim() && <button disabled={busy} onClick={() => action(() => onBranch(event.id))}>
                  <GitBranch size={16} /> Nghiên cứu theo nhánh
                </button>}
                <button onClick={() => navigator.clipboard.writeText(event.answer).catch(e => setError(e.message))}><Copy size={14} /> Copy</button>
              </div>}
              {["error", "cancelled", "interrupted"].includes(event.status) && <button onClick={() => { setMessage(event.question); setFiles(attachments(event.files)); input.current?.focus(); }}>Dùng lại câu hỏi</button>}
            </article>
          </React.Fragment>)}
          {chatPartial && <article className="message bot preview"><pre>{chatPartial}</pre></article>}
        </QuestionScroll>
        <ReadingComposer readingFocus={readingFocus} inputRef={input}>
          {attachmentsAllowed ? <AttachmentList cid={cid} files={files} disabled={busy || uploading}
            onRemove={file => setFiles(old => old.filter(item => item.path !== file.path))} /> :
            apiProvider ? <small className="muted">{apiProvider.label} chỉ nhận văn bản.</small> : chatgptAllowed && <FreeAttachmentNotice />}
          <textarea ref={input} rows={1} aria-label="Câu hỏi Chat realtime" placeholder="Nhập câu hỏi… Enter để gửi, Shift + Enter xuống dòng"
            disabled={!chatgptAllowed}
            value={message} onChange={e => setMessage(e.target.value)} onKeyDown={e => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
            onPaste={e => { if (!attachmentsAllowed) return; const images = [...e.clipboardData.files].filter(file => file.type.startsWith("image/")); if (images.length) { e.preventDefault(); upload(images); } }} />
          <input type="file" multiple hidden ref={fileInput} disabled={!attachmentsAllowed} onChange={e => { upload([...e.target.files]); e.target.value = ""; }} />
          <div className="composer-actions"><div className="inline">
            <button disabled={uploading || !attachmentsAllowed} onClick={() => fileInput.current?.click()}><Paperclip size={16} /> Attach files</button>
            <button disabled={uploading || !attachmentsAllowed} onClick={screenshot}><Camera size={16} /> Screenshot</button>
            <button title="Lên đầu" onClick={() => chatScroll.current?.scrollTo({ top: 0 })}><ArrowUp size={16} /></button>
            <button title="Xuống cuối" onClick={() => chatScroll.current?.scrollTo({ top: chatScroll.current.scrollHeight })}><ArrowDown size={16} /></button>
          </div><button className="primary" disabled={!chatgptAllowed || actionsTabFull || busy || uploading || !message.trim()} onClick={() => send()}><Send size={16} /> Send</button></div>
        </ReadingComposer>
      </section>
      <section className="rt-summary-column" aria-label="Tóm tắt realtime">
        <div className="rt-lane-status">
          <strong>Tóm tắt cuộc trò chuyện</strong><small>{lanes.summary?.detail || "Tab riêng · cùng chu kỳ cập nhật"}</small>
          <label className="toggle"><input type="checkbox" aria-label="Tự cuộn Tóm tắt" checked={followSummary}
            onChange={e => setFollowSummary(e.target.checked)} />Tự cuộn</label>
        </div>
        <div className="rt-summaries scroll" ref={summaryScroll}>
          {!summaries.length && <p className="muted rt-empty">Mỗi lượt thêm một bản tóm tắt phần mới. Nội dung được lưu vào cuộc hội thoại.</p>}
          {summaries.map(event => <article className="rt-summary" key={event.id}><time>{stamp(event.created_at)}</time><Md text={event.markdown ?? event.answer} />{answerSource(event)}</article>)}
          {summaryPartial && <article className="rt-summary preview"><pre className="partial">{summaryPartial}</pre></article>}
        </div>
      </section>
    </div>
    {!popup && editingPrompt && <PromptModal kind="chat" selected={config.prompt} api={api} post={post} close={() => setEditingPrompt(false)}
      done={async name => { setConfig(old => ({ ...old, prompt: name })); setEditingPrompt(false); await refreshPrompts(); }} />}
  </div>;
}
