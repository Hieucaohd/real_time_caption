import { LocaleProvider, useLocale } from "./locale";
import React, { useCallback, useState, useEffect, useLayoutEffect, useRef } from "react";
import { createRoot } from "react-dom/client";
import Md from "./MarkdownResponse";
import { copyText } from "./copyText";
import ResearchTab from "./ResearchTab";
import ResponseSource from "./ResponseSource";
import OpenChatGPTAnswer from "./OpenChatGPTAnswer";
import QuestionScroll from "./QuestionScroll";
import ReadingComposer from "./ReadingComposer";
import FormulaButton from "./FormulaButton";
import QuestionText from "./QuestionText";
import usePeekPanel from "./usePeekPanel";
import AttachmentList from "./AttachmentList";
import AnswerExportLinks from "./AnswerExportLinks";
import LLMSetupDialog, { ChatGPTPlanField, FreeAttachmentNotice, LLMModelField, LLMProviderField, SignedOutNotice, loginStatusLabel } from "./ChatGPTProfile";
import { apiProviderInfo, isApiAnswer } from "./llmProviders";
import OllamaSettings from "./OllamaSettings";
import LLMTabSettings from "./LLMTabSettings";
import WorkspaceNavigation from "./WorkspaceNavigation";
import JobNotifications from "./JobNotifications";
import ChatOptions from "./ChatOptions";
import PromptModal from "./PromptModal";
import LiveCaptionsSettings from "./LiveCaptionsSettings";
import ChromeTranslatorSettings from "./ChromeTranslatorSettings";
import TranslationReading from "./TranslationReading";
import RealtimeChat from "./RealtimeChat";
import RealtimePopup from "./RealtimePopup";
import useGoogleTranslationStream from "./useGoogleTranslationStream";
import RecopyAnswer from "./RecopyAnswer";
import NameModal from "./NameModal";
import ArchivedConversations from "./ArchivedConversations";
import ConversationActions from "./ConversationActions";
import ConversationShare from "./ConversationShare";
import VocaCollectionPicker from "./VocaCollectionPicker";
import { chromeTranslator } from "./chromeTranslator";
import { createChatGPTTabLoader } from "./chatGPTTabs";
import {
  chatPreferences, savedChatPreferences, summaryPreferences, savedSummaryPreferences,
  vocabPreferences, savedVocabPreferences,
} from "./chatPreferences";
import {
  AudioLines,
  Plus,
  Search,
  Settings,
  Play,
  Pause,
  Download,
  Upload,
  ExternalLink,
  Copy,
  Eye,
  EyeOff,
  MessageSquare,
  BookOpen,
  BookA,
  Languages,
  FileText,
  PanelTop,
  Pencil,
  Archive,
  RefreshCw,
  Save,
  X,
  Send,
  Paperclip,
  Camera,
  Check,
  ArrowDown,
  ArrowUp,
  Square,
  GitBranch,
  PanelLeftOpen,
  Pin,
  PinOff,
  Maximize2,
  Minimize2,
} from "lucide-react";
import "katex/dist/katex.min.css";
import "./style.css";
import "./reading-layout.css";
import "./response-markdown.css";
import "./theme.css";
import "./job-notifications.css";
import "./formula.css";

// Unique per document, including duplicated app tabs. Chrome automation uses this
// marker to return to the exact caller without reloading its draft or modal.
const appTabId = crypto.randomUUID();
document.documentElement.dataset.rtcTabId = appTabId;
window.__rtcChromeTranslator = chromeTranslator;

async function api(path, options = {}, raw = false) {
  const headers = { "X-RTC-Client": "web", "X-RTC-Tab": appTabId, ...options.headers };
  if (options.body && !(options.body instanceof FormData)) {
    headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(options.body);
  }
  const response = await fetch("/api" + path, { ...options, headers });
  if (!response.ok) {
    if (path === "/chatgpt/login-status" && [404, 405].includes(response.status)) {
      throw new Error("Backend chưa hỗ trợ kiểm tra đăng nhập. Dùng stop_web.bat rồi mở lại ứng dụng.");
    }
    let detail;
    try {
      detail = (await response.json()).detail;
    } catch {
      detail = response.statusText;
    }
    if (path === "/settings" && Array.isArray(detail) && detail.some(item =>
      item.type === "extra_forbidden" && ["chatgpt_plan", "web_language"].includes(item.loc?.at(-1)))) {
      throw new Error("Backend đang chạy bản cũ. Dùng stop_web.bat, mở lại ứng dụng rồi lưu cài đặt.");
    }
    const messages = Array.isArray(detail)
      ? detail.map((item) => typeof item.msg === "string" ? item.msg.replace(/^Value error, /, "") : "").filter(Boolean)
      : [];
    throw new Error(typeof detail === "string" ? detail
      : [...new Set(messages)].join(" · ") || "Yêu cầu không hợp lệ. Vui lòng kiểm tra lại thông tin.");
  }
  return raw ? response : response.json();
}
const post = (path, body = {}) => api(path, { method: "POST", body });
const loadOllamaModels = base_url => post("/ollama/models", { base_url });
const webTranslationEngines = ["chrome", "google_web", "ollama"];
const supportsLiveTranslation = engine => engine === "chrome" || engine === "ollama";
const llmTabs = new Set(["chat", "summary", "research", "vocab", "realtime"]);
const tabs = [
  ["transcript", FileText, "Transcript"],
  ["chat", MessageSquare, "Chat"],
  ["research", GitBranch, "Nghiên cứu theo nhánh"],
  ["summary", BookOpen, "Summary"],
  ["translation", Languages, "Translation"],
  ["vocab", BookA, "Vocabulary"],
  ["realtime", MessageSquare, "Chat realtime"],
];
const llmTabChoices = tabs.filter(([key]) => llmTabs.has(key));
const workspaceTabOrder = ["realtime", "translation", "summary", "chat", "research", "transcript", "vocab"];
const workspaceTabs = workspaceTabOrder.map(key => tabs.find(([id]) => id === key));
function Button({ children, icon: Icon, className = "", ...props }) {
  return (
    <button className={className} {...props}>
      {Icon && <Icon size={16} />} {children}
    </button>
  );
}
function Field({ label, children }) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
    </label>
  );
}
function Toggle({ label, checked, onChange, disabled }) {
  return (
    <label className="toggle">
      <input
        type="checkbox"
        checked={!!checked}
        disabled={disabled}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span>{label}</span>
    </label>
  );
}
function Empty({ icon: Icon = FileText, title, text }) {
  return (
    <div className="empty">
      <Icon size={32} />
      <h3>{title}</h3>
      <p>{text}</p>
    </div>
  );
}
function TranscriptActions({ hidden, onCopy, onToggle, downloadUrl }) {
  const { t } = useLocale();
  const copyLabel = t("Copy");
  const toggleLabel = t(hidden ? "Hiện lại" : "Clear view");
  const downloadLabel = t("Download");

  return (
    <div className="transcript-actions" role="group" aria-label={t("Thao tác bản ghi")}>
      <Button type="button" icon={Copy} aria-label={copyLabel} title={copyLabel} onClick={onCopy}>
        <span>{copyLabel}</span>
      </Button>
      <Button type="button" icon={hidden ? Eye : EyeOff} aria-label={toggleLabel} title={toggleLabel} onClick={onToggle}>
        <span>{toggleLabel}</span>
      </Button>
      <a className="button" href={downloadUrl} download aria-label={downloadLabel} title={downloadLabel}>
        <Download size={16} aria-hidden="true" />
        <span>{downloadLabel}</span>
      </a>
    </div>
  );
}
const stamp = (text, language) =>
  text
    ? new Date(text).toLocaleString(language === "en" ? "en-GB" : "vi-VN", {
        day: "2-digit",
        month: "2-digit",
        hour: "2-digit",
        minute: "2-digit",
      })
    : "";

const vocabularyWords = (value) => Array.isArray(value)
  ? value.filter((item) => typeof item?.word === "string" && item.word.trim())
  : [];
const vocabularyCardKey = (word) => JSON.stringify([
  word.word.trim().toLowerCase(), word.sentence || "", word.translation || "", word.meaning || "",
]);

function App() {
  const { language, setLanguage, t } = useLocale();
  const dateLabel = (value) => stamp(value, language);
  const [boot, setBoot] = useState(null),
    [detail, setDetail] = useState(null);
  const settings = boot?.settings || {};
  useEffect(() => {
    if (settings.web_language) setLanguage(settings.web_language);
  }, [settings.web_language, setLanguage]);
  useEffect(() => {
    document.title = t("Real-time Caption");
  }, [t]);
  const globalProvider = apiProviderInfo(settings.llm_provider);
  const chatgptAllowed = settings.chatgpt_login_status === "signed_in";
  const globalTarget = {
    provider: settings.llm_provider || "chatgpt",
    model: settings[`${settings.llm_provider}_model`],
    allowed: globalProvider ? (settings.llm_allowed ?? settings[`${settings.llm_provider}_key_saved`]) : chatgptAllowed,
  };
  const globalProviderLocked = !!globalProvider && !globalTarget.allowed;
  const settingsRevision = useRef(0);
  const translationRevision = useRef(0);
  const llmRevision = useRef(0);
  const vocabJobRevision = useRef(0);
  const [cid, setCid] = useState(
    localStorage.getItem("rtc-conversation") || "",
  );
  const conversationReady = !!cid && detail?.conversation?.id === cid;
  const llmPreferences = conversationReady && detail.llm_tab_targets ? detail : null;
  const llmBackendOutdated = conversationReady && !llmPreferences;
  const targetFor = key => llmPreferences?.llm_tab_targets?.[key] || (cid && llmTabs.has(key)
    ? { ...globalTarget, allowed: false } : globalTarget);
  const tabLocked = key => key !== "research" && globalProviderLocked && llmTabs.has(key) && !llmPreferences?.llm_tab_overrides?.[key];
  const cidRef = useRef(cid);
  const uiInitialized = useRef(false);
  cidRef.current = cid;
  const [selectedTab, setTab] = useState("transcript"),
    [query, setQuery] = useState(""),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [viewedJobs, setViewedJobs] = useState(() => new Set());
  const [settingsTab, setSettingsTab] = useState(null);
  const [notificationPanel, setNotificationPanel] = useState(null);
  const updateNotificationPanel = useCallback(open => {
    if (open === "notifications") setSettingsTab(null);
    setNotificationPanel(open);
  }, []);
  const tab = tabLocked(selectedTab) ? "transcript" : selectedTab;
  const target = targetFor(tab);
  const apiProvider = apiProviderInfo(target.provider);
  const llmAllowed = target.allowed;
  const [settingsOpen, setSettingsOpen] = useState(false),
    [promptKind, setPromptKind] = useState(null);
  const [conversationDialog, setConversationDialog] = useState(null);
  const [archiveOpen, setArchiveOpen] = useState(false), [archivePending, setArchivePending] = useState("");
  const [shareConversation, setShareConversation] = useState(null);
  const archiveRequest = useRef(""), archiveRevision = useRef(0);
  const [transferring, setTransferring] = useState("");
  const [togglingPopup, setTogglingPopup] = useState(false);
  const popupPending = useRef(false);
  const transferRef = useRef(false), importInput = useRef(null);
  const [researchFocus, setResearchFocus] = useState(null);
  const [showHiddenResearch, setShowHiddenResearch] = useState(null);
  const [sidebarPinned, setSidebarPinned] = useState(true),
    [readingFocus, setReadingFocus] = useState(false),
    [readingSidebarPinned, setReadingSidebarPinned] = useState(() => localStorage.getItem("rtc-reading-sidebar-pinned") === "true");
  const sidebarDocked = readingFocus ? readingSidebarPinned : sidebarPinned;
  const sidebar = usePeekPanel(!sidebarDocked);
  const [chromeTabs, setChromeTabs] = useState([]),
    [loadingTabs, setLoadingTabs] = useState(false);
  const tabLoader = useRef(null), tabLoads = useRef(0), chatPreparation = useRef(0);
  if (!tabLoader.current) tabLoader.current = createChatGPTTabLoader(api, post);
  const [chatDraft, setChatDraft] = useState(null);
  const [chatTabCheck, setChatTabCheck] = useState(0);
  const [chatTabWarning, setChatTabWarning] = useState("");
  const [savingChat, setSavingChat] = useState(false);
  const [summaryDraft, setSummaryDraft] = useState({});
  const [savingSummary, setSavingSummary] = useState(false);
  const [vocabDraft, setVocabDraft] = useState({});
  const [savingVocab, setSavingVocab] = useState(false);
  const [savingVocaCollection, setSavingVocaCollection] = useState(false);
  const [preparingChatTab, setPreparingChatTab] = useState(false);
  const [message, setMessage] = useState(""),
    [files, setFiles] = useState([]),
    [uploading, setUploading] = useState(false);
  const [summaryId, setSummaryId] = useState(null);
  const [words, setWords] = useState(""),
    [vocabSentence, setVocabSentence] = useState(""),
    [submittingVocab, setSubmittingVocab] = useState(false);
  const vocabInput = useRef(null), vocabScroll = useRef(null);
  const [lineId, setLineId] = useState(null),
    [history, setHistory] = useState([]);
  const [follow, setFollow] = useState(true),
    [hiddenTranscript, setHiddenTranscript] = useState(false),
    [lastCount, setLastCount] = useState(0);
  const transcriptEnd = useRef(null),
    fileInput = useRef(null),
    chatScroll = useRef(null);
  const chatFollowing = useRef(true);
  const translationLinesScroll = useRef(null), translationHistoryScroll = useRef(null);
  const [translationFollowOverride, setTranslationFollowOverride] = useState(null);
  const [translationViewOverride, setTranslationViewOverride] = useState(null);
  const [savingTranslation, setSavingTranslation] = useState(false);
  const [savingGoogleModel, setSavingGoogleModel] = useState(false);
  const [tabSettingsSlot, setTabSettingsSlot] = useState(null);
  const [translationDraft, setTranslationDraft] = useState(null);
  const messageInput = useRef(null);
  useLayoutEffect(() => {
    const area = messageInput.current;
    if (!area) return;
    area.style.height = "0px";
    area.style.height = Math.min(140, Math.max(36, area.scrollHeight)) + "px";
  }, [message, tab, readingFocus, sidebarDocked]);
  const jobSeen = useRef(new Set());
  const [dismissedCaptureError, setDismissedCaptureError] = useState("");
  const captureError = boot?.capture?.error || boot?.translation_error || "";
  useEffect(() => { setDismissedCaptureError(""); }, [captureError, boot?.capture?.conversation_id]);
  const visibleError = error ? t(error) : captureError === dismissedCaptureError ? ""
    : boot?.capture?.error ? t(captureError)
      : captureError && t("Dịch: {error} Transcript vẫn được thu bình thường khi đang ghi.", { error: t(captureError) });
  const active = boot?.capture?.active;
  const needsChatGPTProfile = !settings.chatgpt_plan || !settings.chatgpt_login_status;
  const needsLLMSetup = globalProvider
    ? settings[`${settings.llm_provider}_setup_complete`] === false
    : needsChatGPTProfile;
  const canCheckChatTab = !!boot && !!llmPreferences && !needsChatGPTProfile && chatgptAllowed && targetFor("chat").provider === "chatgpt";
  const attachmentsAllowed = !apiProvider && chatgptAllowed && settings.chatgpt_plan !== "free";
  const captureSource = !active && !chatgptAllowed ? "windows" : boot?.capture?.source || settings.web_capture_source || "windows";
  const chatConfig = chatDraft || chatPreferences(settings);
  const summaryConfig = { ...summaryPreferences(settings), ...summaryDraft };
  const summaryPrompts = boot?.prompts?.summary || [];
  const summaryPrompt = summaryPrompts.includes(summaryConfig.prompt)
    ? summaryConfig.prompt : summaryPrompts.at(-1) || "";
  const vocabConfig = { ...vocabPreferences(settings), ...vocabDraft };
  function setSummaryOption(key, value) {
    setSummaryDraft(old => ({ ...old, [key]: value }));
  }
  function summaryPromptPicker() {
    return <select
      aria-label={t("summary Prompt")}
      title={summaryPrompt || t("summary Prompt")}
      value={summaryPrompt}
      disabled={savingSummary || !summaryPrompts.length}
      onChange={(e) => setSummaryOption("prompt", e.target.value)}
    >
      {!summaryPrompts.length && <option value="">{t("Mặc định")}</option>}
      {summaryPrompts.map(prompt => <option key={prompt} value={prompt}>{prompt}</option>)}
    </select>;
  }
  function setVocabOption(key, value) {
    setVocabDraft(old => ({ ...old, [key]: value }));
  }
  const chatSelectedTab = chatConfig.selected_tab;
  const chatConfigRef = useRef(chatConfig);
  chatConfigRef.current = chatConfig;
  useEffect(() => {
    if (boot) setChatDraft((old) => old || chatPreferences(boot.settings));
  }, [!!boot]);
  useLayoutEffect(() => {
    if (!boot) return;
    const theme = settings.web_theme === "dark" ? "dark" : "light";
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem("rtc-theme", theme); } catch { /* SQLite remains authoritative. */ }
  }, [settings.web_theme]);
  const current = boot?.conversations.find((c) => c.id === cid);
  const activeConversations = (boot?.conversations || []).filter(c => !c.archived_at);
  const archivedConversations = (boot?.conversations || []).filter(c => c.archived_at)
    .sort((a, b) => b.archived_at.localeCompare(a.archived_at));
  const busyJob = boot?.jobs.find((j) =>
    !j.lan_guest && ["queued", "working"].includes(j.status),
  );
  const conversationJobs = (boot?.jobs || []).filter(job => job.conversation_id === cid);
  const detailReady = detail?.conversation?.id === cid;
  const realtimeJobs = detailReady ? detail.realtime_activity || [] : [];
  const jobs = conversationJobs.filter(job => job.kind === tab);
  const jobActions = {
    onCancel: job => action(() => post(`/jobs/${job.id}/cancel`)),
    onRetry: job => job.kind === "vocab" ? retryVocab(job) : action(() => post(`/jobs/${job.id}/retry`, job.error_code === "chatgpt_tab_closed"
      ? { selected_tab: chatConfigRef.current.selected_tab } : undefined)),
    canRetry: job => (job.kind === "vocab" || !busyJob) && (!llmTabs.has(job.kind) || targetFor(job.kind).allowed)
      && (job.error_code !== "chatgpt_tab_closed" || !!chatSelectedTab),
  };
  const messages = detail?.messages || [];
  const chatMessages = tab === "chat" ? messages.filter(m => m.kind === "chat") : [];
  const summaries = tab === "summary" ? messages.filter(m => m.kind === "summary" && m.role === "bot") : [];
  const selectedSummary = summaries.find(m => m.id === summaryId) || summaries.at(-1);
  const translationFollow = translationFollowOverride ?? settings.translation_auto_scroll ?? true;
  const savedLanguages = detail?.conversation?.id === cid ? detail.translation_languages : null;
  const translationLanguages = savedLanguages ?? { source: settings.translation_source, target: settings.translation_target };
  const languageDraft = translationDraft?.cid === cid ? translationDraft : translationLanguages;
  const googleTranslation = settings.translation_engine === "google_web";
  const invalidTranslationPair = languageDraft.source === languageDraft.target;
  const showRealtimeTranslation = supportsLiveTranslation(settings.translation_engine) && settings.translation_partial;
  const translationActionsDisabled = !savedLanguages || savingGoogleModel || savingTranslation || invalidTranslationPair;
  const googleReading = useGoogleTranslationStream(cid, settings.translation_engine, savedLanguages?.source, savedLanguages?.target);
  const translationView = googleTranslation ? "parallel" : (translationViewOverride ?? settings.translation_view ?? "history");
  const latestTranslationLine = detail?.lines?.findLast((line) => line.last_state?.endsWith(": done"))?.id
    || detail?.lines?.at(-1)?.id;
  const lastTranslationSource = detail?.lines?.at(-1)?.id;
  useLayoutEffect(() => {
    if (tab !== "translation" || !translationFollow) return;
    if (latestTranslationLine) setLineId(latestTranslationLine);
    const list = translationLinesScroll.current;
    if (list) list.scrollTop = list.scrollHeight;
  }, [tab, cid, translationView, translationFollow, latestTranslationLine, lastTranslationSource]);
  useLayoutEffect(() => {
    if (tab !== "translation" || !translationFollow) return;
    const panel = translationHistoryScroll.current;
    if (panel) panel.scrollTop = panel.scrollHeight;
  }, [tab, translationView, translationFollow, history, boot?.translation_preview]);

  function choose(id) {
    setCid(id);
    cidRef.current = id;
    chatFollowing.current = true;
    localStorage.setItem("rtc-conversation", id);
    setDetail(null);
    setTranslationDraft(null);
    setFiles([]);
    setSummaryId(null);
    setLineId(null);
    setHistory([]);
    setHiddenTranscript(false);
    setWords("");
    setVocabSentence("");
    setResearchFocus(null);
    setShowHiddenResearch(null);
    setSettingsTab(null);
    setNotificationPanel(null);
  }
  async function refresh() {
    const revision = settingsRevision.current;
    const jobRevision = vocabJobRevision.current;
    const archiveVersion = archiveRevision.current;
    const data = await api("/bootstrap");
    if (archiveVersion !== archiveRevision.current) return;
    if (!uiInitialized.current && data.ui_defaults) {
      uiInitialized.current = true;
      setTab(data.ui_defaults.initial_tab);
      const pin = localStorage.getItem("rtc-sidebar-pinned");
      setSidebarPinned(pin === null ? !data.ui_defaults.sidebar_hidden && !window.matchMedia("(max-width: 760px)").matches : pin === "true");
      setReadingFocus(data.ui_defaults.reading_focus);
      setFollow(data.ui_defaults.transcript_auto_scroll);
      setLastCount(data.settings.transcript_export_max_lines ?? 0);
    }
    setBoot(old => ({ ...data,
      settings: old && revision !== settingsRevision.current ? old.settings : data.settings,
      jobs: old && jobRevision !== vocabJobRevision.current ? old.jobs : data.jobs,
    }));
    let selected = cidRef.current;
    if (!data.conversations.some((c) => c.id === selected)) {
      selected = data.conversations.find(c => !c.archived_at)?.id || "";
      choose(selected);
    }
    if (selected) {
      const languagesRevision = translationRevision.current;
      const targetRevision = llmRevision.current;
      const globalRevision = settingsRevision.current;
      const result = await api("/conversations/" + selected);
      if (cidRef.current === selected && translationRevision.current === languagesRevision
          && llmRevision.current === targetRevision && settingsRevision.current === globalRevision) setDetail(result);
    }
    for (const job of data.jobs) {
      if (job.kind === "chat" && job.status === "error" && job.tab_recovery && !jobSeen.current.has(job.id)) {
        jobSeen.current.add(job.id);
        const recovered = job.tab_recovery;
        // Do not override a tab the user deliberately selected while waiting.
        if (chatConfigRef.current.selected_tab === recovered.old_key) {
          chatPreparation.current += 1;
          setPreparingChatTab(false);
          setChromeTabs(recovered.tabs);
          const next = { ...chatConfigRef.current, selected_tab: recovered.selected_tab,
            selected_tab_title: recovered.selected_tab_title };
          chatConfigRef.current = next;
          setChatDraft(next);
        }
      }
    }
  }
  useEffect(() => {
    let live = true,
      timer;
    const tick = async () => {
      try {
        await refresh();
      } catch (e) {
        if (live) setError(e.message);
      }
      if (live) timer = setTimeout(tick, 1000);
    };
    tick();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, []);
  useEffect(() => {
    if (cid) refresh().catch((e) => setError(e.message));
  }, [cid]);
  useEffect(() => {
    if (tab !== "chat" || !canCheckChatTab || chatConfig.new_chat) return;
    prepareChatTab();
    return () => { chatPreparation.current += 1; };
  }, [tab, chatTabCheck, canCheckChatTab, chatConfig.new_chat]);
  useEffect(() => {
    if (follow && tab === "transcript")
      transcriptEnd.current?.scrollIntoView({ block: "end" });
  }, [detail?.transcript, boot?.capture?.partial, tab]);
  useEffect(() => {
    if (tab !== "chat") chatFollowing.current = true;
    else if (chatFollowing.current && chatScroll.current) chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
  }, [chatMessages.length, busyJob?.kind === "chat" ? busyJob.partial : "", tab]);
  useEffect(() => {
    setHistory([]);
  }, [lineId]);
  useEffect(() => {
    if (!lineId) return;
    let live = true;
    api("/translation/" + lineId + "/history")
      .then((value) => { if (live) setHistory(value); })
      .catch((e) => { if (live) setError(e.message); });
    return () => { live = false; };
  }, [lineId, detail?.lines?.find((l) => l.id === lineId)?.last_state]);
  useEffect(() => {
    if (notice) {
      const timer = setTimeout(() => setNotice(""), 3500);
      return () => clearTimeout(timer);
    }
  }, [notice]);
  async function action(fn) {
    setError("");
    try {
      const value = await fn();
      await refresh();
      return value;
    } catch (e) {
      setError(e.message);
    }
  }
  async function changeSettings(values) {
    const updated = await api("/settings", { method: "PATCH", body: values });
    settingsRevision.current += 1;
    setBoot((old) => ({ ...old, settings: updated }));
    return updated;
  }
  async function saveTabLLM(scope, values) {
    const updated = await api(`/conversations/${cid}/llm-tabs/${scope}`, { method: "PUT", body: values });
    if (cidRef.current === cid) {
      llmRevision.current += 1;
      setDetail(old => {
        if (old?.conversation?.id !== cid) return old;
        const overrides = { ...old.llm_tab_overrides };
        if (updated.llm_tab_overrides[scope]) overrides[scope] = updated.llm_tab_overrides[scope];
        else delete overrides[scope];
        return { ...old, llm_tab_overrides: overrides,
          llm_tab_targets: { ...old.llm_tab_targets, [scope]: updated.llm_tab_targets[scope] } };
      });
      setNotice("Đã lưu cấu hình AI cho cuộc hội thoại này.");
    }
  }
  async function scanChatGPTLogin(plan, selectProvider = false) {
    const values = plan ? { chatgpt_plan: plan } : {};
    if (selectProvider) values.select_provider = true;
    const result = await post("/chatgpt/login-status", values);
    settingsRevision.current += 1;
    setBoot((old) => ({ ...old, settings: result.settings }));
    return result;
  }
  async function toggleTranscriptPopup() {
    if (popupPending.current) return;
    popupPending.current = true;
    setTogglingPopup(true);
    try { await action(() => post("/overlay")); }
    finally { popupPending.current = false; setTogglingPopup(false); }
  }
  async function selectTranslationLanguage(key, value) {
    if (!savedLanguages || savingTranslation || savingGoogleModel) return;
    const { source, target } = { ...languageDraft, [key]: value };
    if (source === savedLanguages.source && target === savedLanguages.target) {
      setTranslationDraft(null);
      return;
    }
    setTranslationDraft({ cid, source, target });
    if (source === target) return;
    setError("");
    setSavingTranslation(true);
    try {
      await api(`/conversations/${cid}/translation-languages`, {
        method: "PUT", body: { source, target },
      });
      translationRevision.current += 1;
      await refresh();
      if (cidRef.current === cid) {
        setNotice("Đã lưu ngôn ngữ dịch cho cuộc hội thoại này.");
      }
    } catch (e) {
      if (cidRef.current === cid) setError(e.message);
    } finally {
      if (cidRef.current === cid) setTranslationDraft(null);
      setSavingTranslation(false);
    }
  }
  function translationLanguageSelect(key, label) {
    return <select aria-label={t(label)} title={t(label)} value={languageDraft[key] || ""}
      disabled={!savedLanguages || savingTranslation || savingGoogleModel}
      aria-invalid={invalidTranslationPair}
      onChange={e => selectTranslationLanguage(key, e.target.value)}>
      {Object.entries(boot.languages).map(([code, name]) => <option key={code} value={code}>{t(name)}</option>)}
    </select>;
  }
  async function saveGoogleModel(model) {
    setSavingGoogleModel(true);
    try { await action(() => changeSettings({ translation_google_web_model: model })); }
    finally { setSavingGoogleModel(false); }
  }
  function create() {
    setConversationDialog({ title: t("New conversation") });
  }
  function pinSidebar(pinned) {
    if (readingFocus) setReadingSidebarPinned(pinned);
    else setSidebarPinned(pinned);
    localStorage.setItem(readingFocus ? "rtc-reading-sidebar-pinned" : "rtc-sidebar-pinned", String(pinned));
    sidebar.close();
    if (!pinned) requestAnimationFrame(() => sidebar.trigger.current?.focus());
  }
  function rename(conversation) {
    setArchiveOpen(false);
    setConversationDialog({ cid: conversation.id, title: conversation.title });
  }
  function openConversationFolder(conversation) {
    return action(() => post(`/conversations/${conversation.id}/open-folder`));
  }
  async function setConversationArchived(id, archived) {
    if (archiveRequest.current) return;
    archiveRequest.current = id;
    setArchivePending(id);
    setError("");
    try {
      const updated = await api(`/conversations/${id}/archive`, { method: "PUT", body: { archived } });
      archiveRevision.current += 1;
      setBoot(old => ({ ...old, conversations: old.conversations.map(c => c.id === id ? updated : c) }));
      if (archived && cidRef.current === id) choose(activeConversations.find(c => c.id !== id)?.id || "");
      setNotice(archived ? "Đã chuyển cuộc hội thoại vào mục Đã lưu trữ." : "Đã khôi phục cuộc hội thoại.");
    } finally {
      archiveRequest.current = "";
      setArchivePending("");
    }
  }
  async function exportConversation() {
    if (!cid || transferRef.current) return;
    transferRef.current = true;
    setTransferring("export"); setError("");
    try {
      const response = await api(`/conversations/${cid}/export`, {}, true);
      const blob = await response.blob();
      const disposition = response.headers.get("Content-Disposition") || "";
      const encoded = disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
      const filename = encoded ? decodeURIComponent(encoded) : disposition.match(/filename="([^"]+)"/)?.[1] || "conversation.rtc-conversation.zip";
      const url = URL.createObjectURL(blob), link = document.createElement("a");
      link.href = url; link.download = filename; document.body.append(link); link.click(); link.remove();
      setTimeout(() => URL.revokeObjectURL(url), 60000);
      setNotice("Đã export hội thoại. Chép file ZIP sang thiết bị khác rồi chọn Import hội thoại.");
    } catch (e) { setError(e.message); }
    finally { transferRef.current = false; setTransferring(""); }
  }
  async function importConversation(file) {
    if (!file || transferRef.current) return;
    transferRef.current = true;
    setTransferring("import"); setError("");
    try {
      const body = new FormData(); body.append("file", file);
      const item = await post("/conversations/import", body);
      choose(item.id); setQuery(""); setTab("transcript");
      await refresh();
      setNotice(t("Đã import bản sao hội thoại: {title}", { title: item.title }));
    } catch (e) { setError(e.message); }
    finally { transferRef.current = false; setTransferring(""); }
  }
  async function scanTabs({ ensure = false, beforeOpen } = {}) {
    if (apiProvider) return [];
    if (!chatgptAllowed) return "Đăng nhập ChatGPT rồi cập nhật Settings.";
    tabLoads.current += 1;
    setLoadingTabs(true);
    try {
      const tabs = await tabLoader.current({ ensure, beforeOpen });
      setChromeTabs(tabs);
      return tabs;
    } catch (e) {
      setError(e.message);
      return e.message;
    } finally {
      tabLoads.current -= 1;
      setLoadingTabs(tabLoads.current > 0);
    }
  }
  async function prepareChatTab() {
    const revision = ++chatPreparation.current;
    const { selected_tab: previous, selected_tab_title: previousTitle } = chatConfigRef.current;
    const oldTab = previousTitle ? t("Tab ChatGPT “{title}”", { title: previousTitle }) : t("Tab ChatGPT đã chọn");
    const missing = previous ? t("{tab} không còn mở. ", { tab: oldTab }) : "";
    let openingTab = false;
    setPreparingChatTab(true);
    setChatTabWarning("");
    try {
      const tabs = await scanTabs({ ensure: true, beforeOpen: () => {
        if (revision !== chatPreparation.current) return false;
        openingTab = true;
        setChatTabWarning(missing + t("Không tìm thấy tab ChatGPT nào. Đang mở tab mới…"));
        return true;
      } });
      if (revision !== chatPreparation.current) return;
      if (!Array.isArray(tabs)) {
        if (openingTab) setChatTabWarning(missing + t("Không mở được tab ChatGPT mới."));
        return;
      }
      const chosen = tabs.find((t) => t.key === previous) || tabs[0];
      setChatDraft((old) => ({ ...(old || chatConfigRef.current),
        selected_tab: chosen.key, selected_tab_title: chosen.title }));
      if (openingTab) setChatTabWarning(missing + t("Đã mở và chọn tab ChatGPT mới “{title}”.", { title: chosen.title }));
      else if (previous && chosen.key !== previous) {
        setChatTabWarning(missing + t("Đã chọn tab đầu tiên trong danh sách: “{title}”.", { title: chosen.title }));
      }
    } catch (e) { setError(e.message); }
    finally { if (revision === chatPreparation.current) setPreparingChatTab(false); }
  }
  async function saveChatSettings() {
    if (savingChat) return;
    setSavingChat(true);
    try {
      const value = { ...chatConfigRef.current };
      value.prompt ||= boot.prompts.chat?.at(-1) || "";
      value.selected_tab_title = chromeTabs.find((t) => t.key === value.selected_tab)?.title || value.selected_tab_title;
      await changeSettings(savedChatPreferences(value));
      setChatDraft(value);
      setNotice("Đã lưu cài đặt Chat và tab ChatGPT đã chọn");
    } catch (e) { setError(e.message); }
    finally { setSavingChat(false); }
  }
  async function saveSummarySettings() {
    if (savingSummary) return;
    setSavingSummary(true);
    setError("");
    try {
      await changeSettings(savedSummaryPreferences({ ...summaryConfig, prompt: summaryPrompt }));
      setSummaryDraft({});
      setNotice("Đã lưu cài đặt Summary cho các cuộc hội thoại mới.");
    } catch (e) { setError(e.message); }
    finally { setSavingSummary(false); }
  }
  async function saveVocabSettings() {
    if (savingVocab) return;
    setSavingVocab(true);
    setError("");
    try {
      await changeSettings(savedVocabPreferences(vocabConfig));
      setVocabDraft({});
      setNotice("Đã lưu cài đặt Vocabulary cho các cuộc hội thoại mới.");
    } catch (e) { setError(e.message); }
    finally { setSavingVocab(false); }
  }
  async function saveVocaCollection(collectionId) {
    if (!cid || savingVocaCollection) return;
    setSavingVocaCollection(true);
    setError("");
    try {
      const saved = await api(`/conversations/${cid}/voca-collection`, {
        method: "PATCH", body: { collection_id: collectionId },
      });
      setBoot((old) => ({ ...old, conversations: old.conversations.map((conversation) =>
        conversation.id === cid ? { ...conversation, voca_collection_id: saved.collection_id } : conversation),
      }));
    } catch (e) { setError(e.message); }
    finally { setSavingVocaCollection(false); }
  }
  async function copy(text) {
    try {
      await copyText(text);
      setNotice("Đã copy");
    } catch (e) {
      setError(e.message);
    }
  }
  async function upload(selected) {
    if (!cid || !attachmentsAllowed) return;
    const target = cid;
    setUploading(true);
    try {
      for (const file of selected) {
        const body = new FormData();
        body.append("file", file);
        const result = await post("/conversations/" + target + "/files", body);
        if (cidRef.current === target) setFiles((old) => [...old, { ...result, type: file.type }]);
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setUploading(false);
    }
  }
  async function screen() {
    if (!attachmentsAllowed) return;
    let stream;
    try {
      stream = await navigator.mediaDevices.getDisplayMedia({
        video: true,
        audio: false,
      });
      const video = document.createElement("video");
      video.srcObject = stream;
      await video.play();
      const canvas = document.createElement("canvas");
      canvas.width = video.videoWidth;
      canvas.height = video.videoHeight;
      canvas.getContext("2d").drawImage(video, 0, 0);
      const blob = await new Promise((resolve) =>
        canvas.toBlob(resolve, "image/png"),
      );
      await upload([new File([blob], "screen.png", { type: "image/png" })]);
    } catch (e) {
      if (e.name !== "NotAllowedError") setError(e.message);
    } finally {
      stream?.getTracks().forEach((t) => t.stop());
    }
  }
  function showVocabJob(job) {
    vocabJobRevision.current += 1;
    setBoot(old => ({ ...old, jobs: old.jobs.some(item => item.id === job.id)
      ? old.jobs.map(item => item.id === job.id ? job : item)
      : [...old.jobs, job],
    }));
  }
  function retryVocab(job) {
    return action(async () => showVocabJob(await post(`/jobs/${job.id}/retry`)));
  }
  async function submitVocab() {
    if (!llmAllowed || !words.trim() || submittingVocab || (vocabConfig.save_voca && savingVocaCollection)) return;
    if ((boot.api_version ?? 0) < 38) {
      setError("Backend đang chạy bản cũ. Khởi động lại ứng dụng để dùng hàng đợi từ vựng.");
      return;
    }
    setSubmittingVocab(true);
    setError("");
    try {
      const job = await post(`/conversations/${cid}/jobs`, {
        ...vocabConfig, kind: "vocab", message: words.trim(), vocab_sentence: vocabSentence.trim(),
      });
      showVocabJob(job);
      if (cidRef.current === cid) {
        setWords(current => current === words ? "" : current);
        setVocabSentence(current => current === vocabSentence ? "" : current);
        if (vocabScroll.current) vocabScroll.current.scrollTop = 0;
        vocabInput.current?.focus();
      }
    } catch (e) {
      setError(e.message);
    } finally {
      setSubmittingVocab(false);
    }
  }
  async function submit(kind) {
    if (!llmAllowed) return;
    if (!apiProvider && kind === "chat" && !chatConfig.new_chat && (preparingChatTab || !chatSelectedTab)) return;
    if (!apiProvider && kind === "summary" && !summaryConfig.selected_tab) {
      setError("Chọn tab ChatGPT trước khi tóm tắt.");
      return;
    }
    const payload = { kind };
    if (kind === "chat")
      Object.assign(payload, {
        ...chatConfig,
        selected_tab: chatConfig.new_chat ? "" : chatSelectedTab,
        message,
        files: attachmentsAllowed ? files.map((f) => f.path) : [],
      });
    if (kind === "summary")
      Object.assign(payload, summaryConfig, { prompt: summaryPrompt });
    await action(async () => {
      await post("/conversations/" + cid + "/jobs", payload);
      if (kind === "chat") {
        if (cidRef.current === cid) chatFollowing.current = true;
        setMessage("");
        setFiles([]);
      }
    });
  }
  const answerExportUrl = mid => `/api/conversations/${cid}/answers/${mid}/export`;
  function openResearchNode(id) {
    if (cidRef.current !== cid) return;
    setResearchFocus({ id, nonce: Date.now() });
    setTab("research");
  }
  function answerActions(m) {
    return (
      <div className="answer-actions">
        {m.kind === "chat" && (m.header === "ChatGPT" || m.header.startsWith("ChatGPT · ")) &&
          <OpenChatGPTAnswer response={m} chatgptAllowed={chatgptAllowed}
            onOpen={() => post(`/conversations/${cid}/answers/${m.id}/open-chatgpt`)} />}
        {m.kind === "chat" && !isApiAnswer(m.header) && <RecopyAnswer key={m.id} disabled={!chatgptAllowed} onCopy={async () => {
          await post(`/conversations/${cid}/answers/${m.id}/recopy`);
          await refresh();
        }} />}
        {m.kind === "chat" && !m.header.startsWith("Error") && (
          <Button
            icon={GitBranch}
            onClick={() =>
              action(async () => {
                const node = await post(
                  "/conversations/" + cid + "/research/import",
                  { message_id: m.id },
                );
                openResearchNode(node.id);
              })
            }
          >
            {t("Nghiên cứu theo nhánh")}
          </Button>
        )}
        <Button icon={Copy} onClick={() => copy(m.content)}>
          {t("Copy")}
        </Button>
        <AnswerExportLinks url={answerExportUrl(m.id)} />
      </div>
    );
  }
  function options(kind) {
    const settingsTarget = targetFor(kind);
    const apiProvider = apiProviderInfo(settingsTarget.provider);
    const attachmentsAllowed = !apiProvider && chatgptAllowed && settings.chatgpt_plan !== "free";
    if (!settingsTarget.allowed) return null;
    if (kind === "chat")
      return (
        <ChatOptions
          apiProvider={apiProvider}
          attachmentsAllowed={attachmentsAllowed}
          value={chatConfig}
          onChange={(patch) => {
            if ("new_chat" in patch) {
              chatPreparation.current += 1;
              setPreparingChatTab(false);
            }
            if ("selected_tab" in patch) {
              chatPreparation.current += 1;
              setPreparingChatTab(false);
              setChatTabWarning("");
              patch = { ...patch, selected_tab_title: chromeTabs.find((t) => t.key === patch.selected_tab)?.title || "" };
            }
            setChatDraft((old) => ({ ...(old || chatConfigRef.current), ...patch }));
          }}
          tabs={chromeTabs}
          scanTabs={prepareChatTab}
          loadingTabs={loadingTabs}
          tabDisabled={preparingChatTab}
          prompts={boot.prompts.chat || []}
          editPrompt={() => setPromptKind("chat")}
          onSave={saveChatSettings}
          saving={savingChat}
          disabled={savingChat}
        />
      );
    return (
      <fieldset className="options chat-options" disabled={savingSummary}>
        {!apiProvider && <Field label={t("ChatGPT tab")}>
          <div className="inline">
            <select
              aria-label={t("summary ChatGPT tab")}
              value={summaryConfig.selected_tab}
              onChange={(e) => setSummaryOption("selected_tab", e.target.value)}
            >
              <option value="">{t("Chọn tab Chrome…")}</option>
              {chromeTabs.map((t) => (
                <option key={t.key} value={t.key}>
                  {t.title}
                </option>
              ))}
              {!chromeTabs.some((t) => t.key === summaryConfig.selected_tab) &&
                summaryConfig.selected_tab && (
                  <option value={summaryConfig.selected_tab}>
                    {t("Tab đã lưu — Refresh để xem")}
                  </option>
                )}
            </select>
            <Button
              icon={RefreshCw}
              title={t("Refresh Chrome tabs")}
              onClick={scanTabs}
              disabled={loadingTabs}
            />
          </div>
        </Field>}
        <Field label={t("Prompt")}>
          <div className="inline">
            {summaryPromptPicker()}
            <Button
              icon={Pencil}
              title={t("Edit prompt")}
              onClick={() => setPromptKind(kind)}
            />
          </div>
        </Field>
        {!apiProvider && <Field label={t("Power")}>
          <select
            aria-label={t("summary Power")}
            value={summaryConfig.power}
            onChange={(e) => setSummaryOption("power", +e.target.value)}
          >
            {["Giữ nguyên", "Instant", "Medium", "High"].map((p, i) => (
              <option key={p} value={i - 1}>
                {t(p)}
              </option>
            ))}
          </select>
        </Field>}
        <Field label={t("Số dòng transcript (0 = tất cả)")}>
          <input
            aria-label={t("summary transcript lines")}
            type="number"
            min="0"
            max="1000000"
            value={summaryConfig.max_lines}
            onChange={(e) => setSummaryOption("max_lines", Math.max(0, +e.target.value))}
          />
        </Field>
        <>
          <Toggle
            label={attachmentsAllowed ? t("Đính kèm transcript") : t("Gửi transcript dưới dạng văn bản")}
            checked={summaryConfig.attach_transcript}
            onChange={(v) => setSummaryOption("attach_transcript", v)}
          />
          {!apiProvider && <Toggle
            label={t("New ChatGPT chat")}
            checked={summaryConfig.new_chat}
            onChange={(v) => setSummaryOption("new_chat", v)}
          />}
        </>
        <Button type="button" icon={Save} disabled={savingSummary || loadingTabs} onClick={saveSummarySettings}>
          {savingSummary ? t("Đang lưu…") : t("Lưu cài đặt Summary")}
        </Button>
      </fieldset>
    );
  }
  const vocabBatches = tab === "vocab" && detail?.conversation?.id === cid ? messages.flatMap((message) => {
    if (message.kind !== "vocab" || message.role !== "bot") return [];
    try {
      const words = vocabularyWords(JSON.parse(message.content));
      return words.length ? [{ id: message.id, createdAt: message.created_at, words }] : [];
    } catch {
      return [];
    }
  }) : [];
  const vocabCards = new Map();
  for (const batch of vocabBatches) {
    for (const word of batch.words) {
      const key = vocabularyCardKey(word);
      const previous = vocabCards.get(key);
      // Voca saves also write a batch. Update the existing card's save status.
      vocabCards.set(key, previous?.voca_status && !word.voca_status
        ? { ...word, voca_status: previous.voca_status, voca_error: previous.voca_error } : word);
    }
  }
  const lookupBatches = new Map(vocabBatches.map(batch => [batch.id, batch.words]));
  const shownWords = new Set();
  function showDefinition(word, id) {
    const key = vocabularyCardKey(word);
    if (shownWords.has(key)) return [];
    shownWords.add(key);
    return [{ id, word: vocabCards.get(key) || word }];
  }
  const lookupCards = tab === "vocab" ? [...jobs].reverse().flatMap(job => {
    if (!job.vocab_words || job.lan_guest) return [];
    const result = lookupBatches.get(job.answer_id) || vocabularyWords(job.result);
    if (result.length) return result.flatMap((word, index) => showDefinition(word, `${job.id}:${index}`));
    return job.vocab_words.map((word, index) => ({
      id: `${job.id}:${index}`, word: { word, sentence: job.vocab_sentence }, job,
    }));
  }) : [];
  const historicalCards = [...vocabBatches].reverse().flatMap(batch =>
    batch.words.flatMap(word => showDefinition(word, vocabularyCardKey(word))));
  const displayCards = [...lookupCards, ...historicalCards];
  const displayWords = displayCards.filter(card => !card.job).map(card => card.word);

  function tabOptions(key) {
    const apiProvider = apiProviderInfo(targetFor(key).provider);
    return <>
      {key === "transcript" && <fieldset className="options" aria-label={t("Tùy chọn transcript")}>
        <Toggle label={t("Auto-scroll")} checked={follow} onChange={setFollow} />
        <Field label={t("Số dòng tải xuống (0 = tất cả)")}>
          <input type="number" min="0" title={t("Download last N lines (0 = all)")} value={lastCount}
            onChange={e => setLastCount(Math.max(0, +e.target.value))} />
        </Field>
      </fieldset>}
      {key === "chat" && options("chat")}
      {key === "summary" && options("summary")}
      {key === "translation" && <>
        <fieldset className="options translation-engine-options" aria-label={t("Cài đặt phương thức dịch")}
          disabled={!savedLanguages || savingTranslation}>
          <Button type="button" onClick={() => setSettingsOpen(true)}>{t("Cài đặt phương thức dịch")}</Button>
          {settings.translation_engine === "chrome" &&
            <ChromeTranslatorSettings source={translationLanguages.source} target={translationLanguages.target} />}
        </fieldset>
        <fieldset className="options" aria-label={t("Cách hiển thị và tự động dịch")}>
          {settings.translation_engine === "google_web" && <Field label={t("Mô hình Google Translate")}>
            <select aria-label={t("Mô hình Google Translate")} value={settings.translation_google_web_model ?? ""}
              title={t("Nếu Google không hiện lựa chọn này cho cặp ngôn ngữ hiện tại, app sẽ dịch theo chế độ của tab.")}
              disabled={savingGoogleModel || savingTranslation} onChange={(e) => saveGoogleModel(e.target.value)}>
              <option value="">{t("Theo tab Google Translate")}</option>
              <option value="classic">{t("Classic")}</option>
              <option value="advanced">{t("Advanced")}</option>
            </select>
          </Field>}
          {settings.translation_engine !== "google_web" && <Button
            icon={BookOpen}
            aria-pressed={translationView === "parallel"}
            disabled={translationViewOverride !== null || savingTranslation}
            onClick={async () => {
              const next = translationView === "parallel" ? "history" : "parallel";
              setTranslationViewOverride(next);
              try { await changeSettings({ translation_view: next }); }
              catch (e) { setError(e.message); }
              finally { setTranslationViewOverride(null); }
            }}
          >
            {translationView === "parallel" ? t("Theo từng câu") : t("Đọc song song")}
          </Button>}
          <Toggle
            label={t("Auto translate")}
            checked={settings.translation_enabled}
            onChange={(v) =>
              action(() => changeSettings({ translation_enabled: v }))
            }
          />
          <Toggle
            label={t("Tự cuộn xuống cuối")}
            checked={translationFollow}
            onChange={async (v) => {
              setTranslationFollowOverride(v);
              try { await changeSettings({ translation_auto_scroll: v }); }
              catch (e) { setError(e.message); }
              finally { setTranslationFollowOverride(null); }
            }}
          />
          {supportsLiveTranslation(settings.translation_engine) && <Toggle
            label={t("Dịch ngay khi đang nói")}
            checked={settings.translation_partial}
            onChange={(v) => action(() => changeSettings({ translation_partial: v }))}
          />}
        </fieldset>
      </>}
      {key === "vocab" && <fieldset className="options" aria-label={t("Tùy chọn Vocabulary")}>
        {!apiProvider && <Toggle
          label={t("New ChatGPT chat")}
          checked={vocabConfig.new_chat}
          onChange={(value) => setVocabOption("new_chat", value)}
          disabled={savingVocab}
        />}
        {!apiProvider && <Field label={t("Power")}>
          <select
            aria-label={t("vocab Power")}
            value={vocabConfig.power}
            onChange={(e) => setVocabOption("power", +e.target.value)}
            disabled={savingVocab}
          >
            {["Giữ nguyên", "Instant", "Medium", "High"].map(
              (p, i) => (
                <option key={p} value={i - 1}>
                  {t(p)}
                </option>
              ),
            )}
          </select>
        </Field>}
        <VocaCollectionPicker perConversation api={api} apiKey={settings.voca_api_key}
          globalId={settings.voca_collection_id} collectionId={current?.voca_collection_id ?? null}
          saving={savingVocaCollection} onChange={saveVocaCollection} />
        <Toggle
          label={t("Tự lưu lên Voca")}
          checked={vocabConfig.save_voca}
          onChange={(value) => setVocabOption("save_voca", value)}
          disabled={savingVocab}
        />
        <Button type="button" icon={Save} disabled={savingVocab} onClick={saveVocabSettings}>
          {savingVocab ? t("Đang lưu…") : t("Lưu cài đặt Vocabulary")}
        </Button>
        <Button type="button" onClick={() => setSettingsOpen(true)}>{t("Cài đặt Voca")}</Button>
      </fieldset>}
      {llmPreferences && llmTabs.has(key) && key !== "realtime" && <LLMTabSettings tab={key} tabs={llmTabChoices}
        settings={settings} preferences={llmPreferences} save={saveTabLLM} openSettings={() => setSettingsOpen(true)} />}
      {globalProviderLocked && !llmBackendOutdated && !needsLLMSetup && !llmTabs.has(key) && llmPreferences &&
        <LLMTabSettings tabs={llmTabChoices} settings={settings} preferences={llmPreferences}
          save={saveTabLLM} openSettings={() => setSettingsOpen(true)} />}
    </>;
  }

  if (!boot)
    return (
      <div className="loading">
        <AudioLines size={38} />
        <h2>{t("Real-time Caption")}</h2>
        <p>{error || t("Đang kết nối…")}</p>
        <Button onClick={() => location.reload()}>{t("Thử lại")}</Button>
      </div>
    );
  return (
    <div
      className={
        "shell compact-workspace " +
        (readingFocus ? "focus-reading" : "")
      }
    >
      <div className={`sidebar-dock${sidebarDocked ? " pinned" : ""}`} ref={sidebar.root} {...sidebar.events}>
        {!sidebarDocked && <button type="button" className="sidebar-peek-trigger" ref={sidebar.trigger}
          aria-label={t("Mở danh sách hội thoại")} title={t("Mở danh sách hội thoại")} aria-controls="conversation-sidebar"
          aria-expanded={sidebar.open} onClick={sidebar.reveal}><PanelLeftOpen size={17} aria-hidden="true" /></button>}
        <aside className="sidebar" id="conversation-sidebar" ref={sidebar.panel} hidden={!sidebarDocked && !sidebar.open}>
        <div className="brand">
          <div className="brand-icon">
            <AudioLines size={22} />
          </div>
          <div>
            {t("Real-time Caption")}<small>{t("YOUR LEARNING WORKSPACE")}</small>
          </div>
          <Button icon={sidebarDocked ? PinOff : Pin} className="sidebar-pin"
            aria-label={sidebarDocked ? t("Thu gọn thanh hội thoại") : t("Ghim thanh hội thoại")}
            title={sidebarDocked ? t("Thu gọn thanh hội thoại") : t("Ghim thanh hội thoại")}
            onClick={() => pinSidebar(!sidebarDocked)} />
        </div>
        <Button className="primary new" icon={Plus} onClick={create}>
          {t("New conversation")}
        </Button>
        <div className="conversation-transfer">
          <Button icon={Download} onClick={exportConversation} disabled={!cid || !!transferring}
            aria-label={t("Export hội thoại")} title={t("Export toàn bộ hội thoại thành ZIP")}>
            {transferring === "export" ? t("Đang export…") : t("Export")}
          </Button>
          <Button icon={Upload} onClick={() => importInput.current.click()} disabled={!!transferring}
            aria-label={t("Import hội thoại")} title={t("Import hội thoại từ file ZIP")}>
            {transferring === "import" ? t("Đang import…") : t("Import")}
          </Button>
          <input ref={importInput} hidden type="file" accept=".zip" aria-label={t("Chọn file hội thoại để import")}
            onChange={(e) => { importConversation(e.target.files[0]); e.target.value = ""; }} />
        </div>
        <div className="search">
          <Search size={15} />
          <input
            aria-label={t("Search conversations")}
            placeholder={t("Tìm cuộc hội thoại…")}
            value={query}
            onChange={(e) => setQuery(e.target.value)}
          />
        </div>
        <div className="section-label">
          {t("CONVERSATIONS")}{" "}<span>{activeConversations.length}</span>
        </div>
        <div id="conversation-list" className="conversation-list">
          {activeConversations
            .filter((c) => c.title.toLowerCase().includes(query.toLowerCase()))
            .map((c) => (
              <div
                className={"conversation " + (c.id === cid ? "selected" : "")}
                key={c.id}
              >
                <button type="button" className="conversation-select" aria-current={c.id === cid ? "true" : undefined}
                  onClick={() => {
                    choose(c.id);
                    if (!sidebarDocked) { sidebar.trigger.current?.focus(); sidebar.close(); }
                  }}>
                  <MessageSquare size={17} />
                  <span className="conversation-info">
                    <strong>{c.title}</strong>
                    <small>
                      {dateLabel(c.updated_at)}{" "}
                      {c.status === "recording" && <span className="live-dot">{t("● LIVE")}</span>}
                    </small>
                  </span>
                </button>
                <ConversationActions conversation={c} archivePending={!!archivePending}
                  onRename={rename} onOpenFolder={openConversationFolder} onShare={setShareConversation}
                  onArchive={item => setConversationArchived(item.id, true).catch(e => setError(e.message))} />
              </div>
            ))}
        </div>
        <div className="sidebar-bottom">
          <div className="sync">
            <span />{" "}{t("Dùng chung dữ liệu với desktop")}
          </div>
          <Button icon={Archive} onClick={() => setArchiveOpen(true)} aria-label={t("Đã lưu trữ")} title={t("Đã lưu trữ")}>
            {t("Đã lưu trữ")}{archivedConversations.length > 0 && ` (${archivedConversations.length})`}
          </Button>
          <Button icon={Settings} onClick={() => setSettingsOpen(true)}>
            {t("Settings")}
          </Button>
        </div>
        </aside>
      </div>
      <main>
        <div className="workspace-top">
          <header>
            <div className="conversation-title">
              {cid ? <WorkspaceNavigation title={current?.title || t("Bắt đầu cuộc hội thoại mới")} tabs={workspaceTabs} tab={tab}
                tabLocked={tabLocked} selectTab={key => {
                  if (key === "chat" && tab === "chat") setChatTabCheck(n => n + 1);
                  else setTab(key);
                }} settingsTab={settingsTab} setSettingsTab={setSettingsTab} notificationsOpen={!!notificationPanel} closeNotifications={() => setNotificationPanel(null)}
                settings={settingsTab && tabOptions(settingsTab)} settingsSlotRef={setTabSettingsSlot} />
                : <h1>{t("Bắt đầu cuộc hội thoại mới")}</h1>}
            </div>
            <div className="header-actions">
              {cid && <JobNotifications key={cid} jobs={conversationJobs} realtimeJobs={realtimeJobs}
                ready={detailReady} viewed={viewedJobs} activePanel={notificationPanel} setActivePanel={updateNotificationPanel}
                markViewed={keys => setViewedJobs(old => new Set([...old, ...keys]))} {...jobActions} />}
              <Button
                icon={readingFocus ? Minimize2 : Maximize2}
                className="reading-focus-toggle"
                aria-pressed={readingFocus}
                title={readingFocus ? t("Thoát tập trung") : t("Tập trung đọc")}
                onClick={() => {
                  sidebar.close();
                  setReadingFocus(v => !v);
                }}
              >
                {readingFocus ? t("Thoát tập trung") : t("Tập trung đọc")}
              </Button>
            </div>
          </header>
          <div className="capture-bar">
            <div className={"source-icon " + (active ? "recording" : "")}>
              <AudioLines size={23} />
            </div>
            <div>
              <select className="capture-source" aria-label={t("Nguồn transcript")} value={captureSource} disabled={active}
                onChange={(e) => action(() => api("/settings", { method: "PATCH", body: { web_capture_source: e.target.value } }))}>
                <option value="windows">Windows Live Captions</option>
                <option value="chatgpt" disabled={!chatgptAllowed}>{t("ChatGPT · Micro")}</option>
              </select>
              <small title={t(captureSource === "chatgpt" && boot.capture.warning || boot.capture.status)}>
                {t(captureSource === "chatgpt" && boot.capture.warning || boot.capture.status)}
              </small>
            </div>
            <span className="source-tag">{captureSource === "chatgpt" ? t("Realtime") : t("Win + Ctrl + L")}</span>
            <Button icon={PanelTop}
              aria-pressed={!!boot.overlay_visible} disabled={togglingPopup}
              title={t("Hiển thị transcript và bản dịch trên các ứng dụng khác")}
              onClick={toggleTranscriptPopup}>
              {boot.overlay_visible ? t("Ẩn popup") : t("Popup transcript")}
            </Button>
            <Button
              className={active ? "stop" : "primary"}
              icon={active ? Pause : Play}
              disabled={!cid && !active}
              onClick={() =>
                action(() =>
                  post(
                    active
                      ? "/capture/pause"
                      : "/conversations/" + cid + "/capture",
                  ),
                )
              }
            >
              {active ? t("Pause") : t("Start / Continue")}
            </Button>
          </div>
        </div>
        {tab === "chat" && !apiProvider && chatgptAllowed && !chatConfig.new_chat && chatTabWarning && (
          <div role="status" className="alert">
            {chatTabWarning}
            <button onClick={() => setChatTabWarning("")} aria-label={t("Đóng thông báo tab ChatGPT")}><X size={16} /></button>
          </div>
        )}
        {llmBackendOutdated && (llmTabs.has(tab) || globalProviderLocked) && <div className="alert" role="status">
          {t("Backend đang chạy bản cũ. Hãy khởi động lại backend để dùng cấu hình AI theo cuộc hội thoại.")}
        </div>}
        {globalProviderLocked && !llmBackendOutdated && !needsLLMSetup && !llmTabs.has(tab) && <>
          <div className="alert" role="status">
            {t("Các tab dùng Settings chung đang khóa. Lưu")}{" "}{t(globalProvider.credentials)}{" "}{t("để mở lại.")}
            <button onClick={() => setSettingsOpen(true)}>{t("Mở Settings")}</button>
          </div>
        </>}
        {llmPreferences && apiProvider && !llmAllowed && llmTabs.has(tab) && tab !== "realtime" && <div className="alert" role="status">
          {t("Lưu")}{" "}{t(apiProvider.credentials)}{" "}{t("trong Settings để gửi câu hỏi.")}
          <button onClick={() => setSettingsOpen(true)}>{t("Mở Settings")}</button>
        </div>}
        {llmPreferences && !apiProvider && !llmAllowed && llmTabs.has(tab) && tab !== "realtime" &&
          <SignedOutNotice openSettings={() => setSettingsOpen(true)} />}
        {busyJob?.kind === "research" && tab !== "research" && (
          <div className="research-notice">
            {t("Đang trả lời một nhánh nghiên cứu.")}{" "}
            <button
              onClick={() => {
                if (cid !== busyJob.conversation_id)
                  choose(busyJob.conversation_id);
                setResearchFocus({ id: busyJob.node_id, nonce: Date.now() });
                setTab("research");
              }}
            >
              {t("Xem tiến độ / hủy")}
            </button>
          </div>
        )}
        {visibleError && (
          <div role="alert" className="alert">
            {visibleError}
            <button onClick={() => { setError(""); setDismissedCaptureError(captureError); }} aria-label={t("Close error")}>
              <X size={16} />
            </button>
          </div>
        )}
        {notice && (
          <div className="toast" role="status">
            <Check size={16} />
            {t(notice)}
          </div>
        )}
        {!cid ? (
          <Empty
            title={t("Không có cuộc hội thoại")}
            text={t("Tạo cuộc hội thoại để ghi transcript, hỏi ChatGPT và lưu kiến thức.")}
          />
        ) : (
          <div className="workspace">
            {(tab === "research" || settingsTab === "research") && (
              <div className="workspace-module" hidden={tab !== "research"}>
              <ResearchTab
                key={cid}
                cid={cid}
                api={api}
                post={post}
                Md={Md}
                settings={settings}
                llmProvider={targetFor("research").provider}
                chatgptAllowed={targetFor("research").allowed}
                switchResearchToChatGPT={() => saveTabLLM("research", { provider: "chatgpt", model: "" })}
                prompts={boot.prompts.chat || []}
                refreshPrompts={refresh}
                chatAttach={chatConfig.attach_transcript}
                chromeTabs={chromeTabs}
                scanTabs={scanTabs}
                loadingTabs={loadingTabs}
                focus={researchFocus}
                goChat={() => setTab("chat")}
                readingFocus={readingFocus}
                uiDefaults={boot.ui_defaults}
                settingsSlot={settingsTab === "research" ? tabSettingsSlot : null}
                settingsOnly={tab !== "research"}
                showHidden={showHiddenResearch ?? boot.ui_defaults?.research_show_hidden ?? false}
                setShowHidden={setShowHiddenResearch}
              />
              </div>
            )}
            {tab === "transcript" && (
              <div className="transcript-view">
                <TranscriptActions hidden={hiddenTranscript}
                  onCopy={() => copy(detail?.transcript || "")}
                  onToggle={() => setHiddenTranscript(hidden => !hidden)}
                  downloadUrl={`/api/conversations/${cid}/transcript?count=${lastCount}`} />
                <div className="transcript scroll">
                  {!detail?.transcript && (
                    <Empty
                      icon={AudioLines}
                      title={t("Sẵn sàng lắng nghe")}
                      text={captureSource === "chatgpt" ? t("Bấm Start để mở tab ChatGPT thu micro. App đọc chữ đang hiện trong ô nhập theo thời gian thực; cho phép micro trong Chrome nếu được hỏi.") : t("Bấm Start, mở Windows Live Captions rồi phát âm thanh có lời nói.")}
                    />
                  )}
                  {!hiddenTranscript && <pre>{detail?.transcript}</pre>}
                  {boot.capture.conversation_id === cid && (
                    <p className="partial">{boot.capture.partial}</p>
                  )}
                  <div ref={transcriptEnd} />
                </div>
              </div>
            )}
            {(tab === "realtime" || settingsTab === "realtime") && <RealtimeChat key={cid} cid={cid} api={api} post={post} prompts={boot.prompts.chat || []} refreshPrompts={refresh}
              chatgptEnabled={targetFor("realtime").allowed} providerSettingsReady={!!llmPreferences} llmProvider={targetFor("realtime").provider} readingFocus={readingFocus} openSettings={() => setSettingsOpen(true)}
              settingsOnly={tab !== "realtime"} settingsSlot={settingsTab === "realtime" ? tabSettingsSlot : null}
              advancedSettings={locked => llmPreferences && <LLMTabSettings tab="realtime" tabs={llmTabChoices} locked={locked}
                settings={settings} preferences={llmPreferences} save={saveTabLLM} openSettings={() => setSettingsOpen(true)} />}
              onBranch={async eventId => {
                const node = await post(`/conversations/${cid}/research/import-realtime/${eventId}`);
                openResearchNode(node.id);
              }} />}
            {tab === "chat" && (
              <>
                <QuestionScroll key={cid} scrollRef={chatScroll} onJump={() => { chatFollowing.current = false; }}
                  questions={chatMessages.filter(m => m.role === "user").map(m => ({ id: m.id, text: m.content }))}>
                  {!chatMessages.length && (
                    <Empty
                      icon={MessageSquare}
                      title={t("Hỏi sâu hơn về nội dung")}
                      text={apiProvider ? t("Gửi câu hỏi và transcript dạng văn bản tới {label}.", { label: apiProvider.label }) : t("Đính kèm transcript, ảnh hoặc tài liệu để ChatGPT trả lời theo ngữ cảnh.")}
                    />
                  )}
                  {chatMessages.map((m) => (
                      <article className={"message " + m.role} key={m.id} data-question-id={m.role === "user" ? m.id : undefined}>
                        <div className="message-meta">
                          {m.role === "bot" ? m.header : t("Bạn")}{" "}
                          <time>{dateLabel(m.created_at)}</time>
                        </div>
                        {m.role === "bot" ? (
                          m.content ? <Md text={m.markdown} /> : <p className="muted">{t("Chưa lấy được nội dung. Bấm “Lấy lại câu trả lời” để copy lại từ ChatGPT.")}</p>
                        ) : (
                          <p className="user-text"><QuestionText text={m.content} /></p>
                        )}
                        <Attachments message={m} cid={cid} />
                        {m.role === "bot" && !isApiAnswer(m.header) && <ResponseSource response={m} chatgptAllowed={chatgptAllowed} onSave={async (values) => {
                          await api(`/conversations/${cid}/answers/${m.id}/source`, { method: "PUT", body: values });
                          await refresh();
                        }} />}
                        {m.role === "bot" && answerActions(m)}
                        {m.role === "user" && (
                          <Button onClick={() => setMessage(m.content)}>
                            {t("Dùng lại câu hỏi")}
                          </Button>
                        )}
                      </article>
                    ))}
                  {jobs
                    .filter((j) => j.status === "working" && j.partial)
                    .map((j) => (
                      <article key={j.id} className="message bot preview">
                        <pre>{j.partial}</pre>
                      </article>
                    ))}
                </QuestionScroll>
                <ReadingComposer readingFocus={readingFocus} inputRef={messageInput}>
                  {attachmentsAllowed ? <AttachmentList files={files} cid={cid}
                    onRemove={(file) => setFiles((old) => old.filter((item) => item.path !== file.path))} />
                    : apiProvider ? <small className="muted">{apiProvider.label}{" "}{t("chỉ nhận văn bản.")}</small> : chatgptAllowed && <FreeAttachmentNotice />}
                  <textarea
                    ref={messageInput}
                    rows={1}
                    aria-label={t("Câu hỏi Chat")}
                    disabled={!llmAllowed}
                    placeholder={t("Nhập câu hỏi… Enter để gửi, Shift + Enter xuống dòng")}
                    value={message}
                    onChange={(e) => setMessage(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter" && !e.shiftKey) {
                        e.preventDefault();
                        if (message.trim() && !busyJob && !uploading)
                          submit("chat");
                      }
                    }}
                    onPaste={(e) => {
                      if (!attachmentsAllowed) return;
                      const images = [...e.clipboardData.files].filter((f) =>
                        f.type.startsWith("image/"),
                      );
                      if (images.length) {
                        e.preventDefault();
                        upload(images);
                      }
                    }}
                  />
                  <div className="composer-actions">
                    <div className="inline">
                      <FormulaButton inputRef={messageInput} onChange={setMessage} disabled={!llmAllowed} />
                      <Button
                        icon={Paperclip}
                        onClick={() => fileInput.current.click()}
                        disabled={uploading || !attachmentsAllowed}
                      >
                        {t("Attach files")}
                      </Button>
                      <Button
                        icon={Camera}
                        onClick={screen}
                        disabled={uploading || !attachmentsAllowed}
                      >
                        {t("Screenshot")}
                      </Button>
                      <Button
                        icon={ArrowUp}
                        title={t("Top")}
                        onClick={() => chatScroll.current.scrollTo({ top: 0 })}
                      />
                      <Button
                        icon={ArrowDown}
                        title={t("Bottom")}
                        onClick={() => {
                          chatFollowing.current = true;
                          chatScroll.current.scrollTop = chatScroll.current.scrollHeight;
                        }}
                      />
                      <input
                        hidden
                        ref={fileInput}
                        type="file"
                        multiple
                        disabled={!attachmentsAllowed}
                        onChange={(e) => {
                          upload([...e.target.files]);
                          e.target.value = "";
                        }}
                      />
                    </div>
                    <Button
                      className="primary"
                      icon={Send}
                      disabled={!llmAllowed || !message.trim() || !!busyJob || uploading || (!apiProvider && !chatConfig.new_chat && (preparingChatTab || !chatSelectedTab))}
                      onClick={() => submit("chat")}
                    >
                      {uploading ? t("Uploading…") : t("Send")}
                    </Button>
                  </div>
                </ReadingComposer>
              </>
            )}
            {tab === "summary" && (
              <div className="summary-view">
                <div className="summary-actions">
                  <select
                    aria-label={t("Lịch sử tóm tắt")}
                    title={t("Lịch sử tóm tắt")}
                    value={selectedSummary?.id ?? ""}
                    onChange={(e) => setSummaryId(+e.target.value)}
                  >
                    <option value="">{t("Chọn bản tóm tắt")}</option>
                    {summaries.map((m) => (
                      <option key={m.id} value={m.id}>
                        {dateLabel(m.created_at)}{" "}{t("· #")}{m.id}
                      </option>
                    ))}
                  </select>
                  <div className="summary-create">
                    <Button
                      type="button"
                      className="primary"
                      icon={BookOpen}
                      aria-label={t("Summarize")}
                      title={t("Summarize")}
                      onClick={() => submit("summary")}
                      disabled={!llmAllowed || !!busyJob || savingSummary}
                    >
                      <span>{t("Summarize")}</span>
                    </Button>
                    {summaryPromptPicker()}
                  </div>
                </div>
                <div className="summary scroll">
                  {selectedSummary ? (
                    <>
                      <Md text={selectedSummary.markdown} />
                      {answerActions(selectedSummary)}
                    </>
                  ) : (
                    <Empty
                      icon={BookOpen}
                      title={t("Kiến thức sau mỗi buổi học")}
                      text={t("Chọn prompt để tóm tắt, giải thích hoặc tạo bài tập từ transcript.")}
                    />
                  )}
                  {jobs
                    .filter((j) => j.status === "working")
                    .map((j) => (
                      <pre className="partial" key={j.id}>
                        {j.partial}
                      </pre>
                    ))}
                </div>
              </div>
            )}
            {tab === "translation" && (
              <div className={`translation-view${invalidTranslationPair ? " invalid-pair" : ""}`}>
                <div className={`translation-reading-head${translationView === "parallel" && showRealtimeTranslation ? " with-realtime" : ""}`}>
                  <header>{translationLanguageSelect("source", "Ngôn ngữ nguồn")}</header>
                  {translationView === "parallel" && showRealtimeTranslation && <header><h3>{t("Dịch realtime")}</h3></header>}
                  <header>
                    {translationLanguageSelect("target", "Ngôn ngữ đích")}
                    <div className="translation-actions">
                      <Button type="button" className="translation-sync" icon={RefreshCw} disabled={translationActionsDisabled}
                        aria-label={t(googleTranslation ? "Đồng bộ bản dịch" : "Translate missing")}
                        title={t(googleTranslation ? "Đồng bộ bản dịch" : "Translate missing")}
                        onClick={() => action(() => post(`/conversations/${cid}/translate`, { force: googleTranslation }))}>
                        <span>{t(googleTranslation ? "Đồng bộ bản dịch" : "Translate missing")}</span>
                      </Button>
                      <Button type="button" icon={Square} aria-label={t("Stop")} title={t("Stop")}
                        onClick={() => action(() => post("/translation/stop"))}>
                        <span>{t("Stop")}</span>
                      </Button>
                    </div>
                  </header>
                  {invalidTranslationPair && <small className="translation-pair-warning" role="status">
                    {t("Chọn hai ngôn ngữ khác nhau.")}
                  </small>}
                </div>
                {translationView === "parallel" ? (
                  <TranslationReading cid={cid} lines={detail?.lines || []} reading={googleReading ?? detail?.translation_reading}
                    capture={boot.capture} follow={translationFollow}
                    source={translationLanguages.source} target={translationLanguages.target}
                    showRealtime={showRealtimeTranslation} />
                ) : <div className="translation-grid">
                  <div className="translation-lines scroll" ref={translationLinesScroll}>
                    {!detail?.lines.length && (
                      <Empty
                        icon={Languages}
                        title={t("Chưa có câu để dịch")}
                        text={t("Ghi transcript hoặc chọn một cuộc hội thoại có sẵn.")}
                      />
                    )}
                    {detail?.lines.map((l) => {
                      const [engine, status] = (l.last_state || "").split(": ", 2);
                      return (
                        <button
                          key={l.id}
                          className={"translation-line " + (l.id === lineId ? "selected" : "")}
                          onClick={() => setLineId(l.id)}
                        >
                          <time>{l.stamp}</time>
                          <p>{l.source_text}</p>
                          <small>{status ? `${t(boot.engines[engine] || engine)} · ${t(status)}` : t("Chưa dịch")}</small>
                        </button>
                      );
                    })}
                  </div>
                  <div className="translation-history scroll" ref={translationHistoryScroll}>
                    <h3>{t("Lịch sử bản dịch")}</h3>
                    {lineId ? (
                      <>
                        <Button
                          className="primary"
                          disabled={translationActionsDisabled}
                          onClick={() =>
                            action(() =>
                              post("/conversations/" + cid + "/translate", {
                                ids: [lineId],
                                force: true,
                              }),
                            )
                          }
                        >
                          {t("Translate / Retry selected")}
                        </Button>
                        {history.map((h) => (
                          <article key={h.id} className="translation-attempt">
                            <small>
                              {t(boot.engines[h.engine] || h.engine)} · {h.source_lang} → {h.target_lang} ·{" "}
                              {t(h.status)} · {dateLabel(h.created_at)}
                            </small>
                            {h.batch_size > 1 && (
                              <details>
                                <summary>{t("Nhóm")}{" "}{h.batch_size}{" "}{t("câu")}</summary>
                                <pre>{h.batch_source}</pre>
                              </details>
                            )}
                            <p>
                              {h.translated_text || t(h.error) || t("Đang xử lý…")}
                            </p>
                            {h.translated_text && (
                              <Button
                                icon={Copy}
                                onClick={() => copy(h.translated_text)}
                              >
                                {t("Copy")}
                              </Button>
                            )}
                          </article>
                        ))}
                      </>
                    ) : (
                      <p className="muted">{t("Chọn một câu để xem và dịch lại.")}</p>
                    )}
                    {supportsLiveTranslation(settings.translation_engine) && settings.translation_partial &&
                      boot.capture.conversation_id === cid && boot.translation_preview && (
                      <div className="partial" aria-label={t("Bản dịch tạm")}>
                        <small>{t("Bản dịch tạm · Câu chưa kết thúc")}</small>
                        <div>{boot.translation_preview}</div>
                      </div>
                    )}
                  </div>
                </div>}
              </div>
            )}
            {tab === "vocab" && (
              <>
                <div className="vocab-view">
                  <div className="vocab-actions">
                    <a
                      className="button"
                      href="https://voca-zeta-five.vercel.app/"
                      target="_blank"
                      rel="noreferrer"
                      aria-label={t("Open Voca ↗")}
                      title={t("Open Voca ↗")}
                    >
                      <ExternalLink size={16} aria-hidden="true" />
                      <span>{t("Open Voca ↗")}</span>
                    </a>
                    <Button
                      type="button"
                      icon={Save}
                      aria-label={t("Save to Voca")}
                      title={t("Save to Voca")}
                      onClick={() =>
                        action(() =>
                          post("/conversations/" + cid + "/jobs", {
                            kind: "voca-save",
                            words: displayWords,
                          }),
                        )
                      }
                      disabled={!displayWords.length || !!busyJob || submittingVocab || !settings.voca_api_key || savingVocaCollection}
                    >
                      <span>{t("Save to Voca")}</span>
                    </Button>
                    {!!vocabBatches.length && <details className="vocab-exports" key={cid}>
                      <summary className="button" aria-label={t("Xuất từ vựng")} title={t("Xuất từ vựng")}>
                        <Download size={16} aria-hidden="true" />
                        <span>{t("Xuất từ vựng")}</span>
                      </summary>
                      <ul className="vocab-export-list scroll" aria-label={t("Các lượt từ vựng đã lưu")}>
                        {[...vocabBatches].reverse().map((batch) => (
                          <li key={batch.id}>
                            <span>
                              <strong>{batch.words[0].word}{batch.words.length > 1 && ` +${batch.words.length - 1}`}</strong>
                              <small>{dateLabel(batch.createdAt)}</small>
                            </span>
                            <div className="inline">
                              <AnswerExportLinks url={answerExportUrl(batch.id)} />
                            </div>
                          </li>
                        ))}
                      </ul>
                    </details>}
                  </div>
                  <div className="vocab-cards scroll" ref={vocabScroll}>
                    {!displayCards.length && (
                      <Empty
                        icon={BookOpen}
                        title={t("Ghi nhớ từ mới trong ngữ cảnh")}
                        text={t("Nhập từ cần tra. Nếu bỏ trống câu ví dụ, ứng dụng sẽ tìm ngữ cảnh trong bản ghi.")}
                      />
                    )}
                    {displayCards.map(({ id, word: w, job }) => (
                      <article className="vocab-card" key={id}>
                        <div>
                          <h3>{w.word}</h3>
                          {!job && <small>{[w.phonetic, w.part_of_speech].filter(Boolean).join(" · ")}</small>}
                        </div>
                        {job ? (
                          ["error", "cancelled"].includes(job.status) ? (
                            <div className="vocab-lookup-error">
                              <p>{t(job.error || "Request stopped")}</p>
                              <Button type="button" icon={RefreshCw} disabled={!jobActions.canRetry(job)}
                                onClick={() => retryVocab(job)}>{t("Thử lại")}</Button>
                            </div>
                          ) : <p className="vocab-pending" role="status" aria-label={t("Đang chờ AI trả lời")}>...</p>
                        ) : <><strong>{w.translation}</strong><p>{w.meaning}</p></>}
                        {w.sentence && <blockquote>
                          {w.sentence}
                          <small>{w.context_translation}</small>
                        </blockquote>}
                        {!job && <small>
                          {w.time} {w.voca_status && "· Voca: " + w.voca_status}{" "}
                          {w.voca_error}
                        </small>}
                      </article>
                    ))}
                  </div>
                </div>
                <form className="composer vocab-composer" onSubmit={(event) => {
                  event.preventDefault();
                  submitVocab();
                }}>
                  <input
                    type="text"
                    ref={vocabInput}
                    aria-label={t("Từ hoặc cụm từ cần tra")}
                    placeholder={t("Nhập từ hoặc cụm từ…")}
                    title={t("Phân cách nhiều từ hoặc cụm từ bằng dấu phẩy.")}
                    value={words}
                    onChange={(event) => setWords(event.target.value)}
                    onPaste={(event) => {
                      const text = event.clipboardData.getData("text");
                      if (!/[\r\n]/.test(text)) return;
                      event.preventDefault();
                      const input = event.currentTarget;
                      input.setRangeText(text.replace(/[\r\n]+/g, ", "), input.selectionStart, input.selectionEnd, "end");
                      setWords(input.value.slice(0, input.maxLength));
                    }}
                    maxLength={100000}
                    disabled={!llmAllowed}
                  />
                  <input
                    type="text"
                    aria-label={t("Câu ví dụ (không bắt buộc)")}
                    placeholder={t("Câu ví dụ (không bắt buộc)")}
                    title={t("Nhập câu chứa từ để dùng câu này làm ngữ cảnh.")}
                    value={vocabSentence}
                    onChange={(event) => setVocabSentence(event.target.value)}
                    maxLength={2000}
                    disabled={!llmAllowed}
                  />
                  <Button
                    type="submit"
                    className="primary"
                    icon={Send}
                    disabled={!llmAllowed || !words.trim() || submittingVocab ||
                      (vocabConfig.save_voca && savingVocaCollection)}
                  >
                    {t("Translate words")}
                  </Button>
                </form>
              </>
            )}
          </div>
        )}
      </main>
      {archiveOpen && <ArchivedConversations conversations={archivedConversations} pending={archivePending}
        restore={id => setConversationArchived(id, false)} rename={rename} openFolder={openConversationFolder} share={setShareConversation}
        close={() => setArchiveOpen(false)}
        open={id => { choose(id); setArchiveOpen(false); }} />}
      {shareConversation && <ConversationShare key={shareConversation.id} conversation={shareConversation}
        api={api} close={() => setShareConversation(null)} />}
      {conversationDialog && <NameModal
        heading={conversationDialog.cid ? t("Đổi tên cuộc hội thoại") : t("Tạo cuộc hội thoại mới")}
        label={t("Tên cuộc hội thoại")} initialTitle={conversationDialog.title}
        submitLabel={t(conversationDialog.cid ? "Lưu tên" : "Tạo cuộc hội thoại")}
        close={() => setConversationDialog(null)}
        save={async (title) => {
          if (conversationDialog.cid) {
            await api("/conversations/" + conversationDialog.cid, { method: "PATCH", body: { title } });
          } else {
            const item = await post("/conversations", { title });
            chatPreparation.current += 1;
            setPreparingChatTab(false);
            setChatTabWarning("");
            setChatDraft(null);
            setSummaryDraft({});
            setVocabDraft({});
            setChatTabCheck((value) => value + 1);
            choose(item.id);
          }
          refresh().catch((e) => setError(e.message));
        }} />}
      {needsLLMSetup && !settingsOpen && <LLMSetupDialog settings={settings}
        loadOllamaModels={loadOllamaModels}
        setupChatGPT={async plan => {
          const result = await scanChatGPTLogin(plan, !!globalProvider);
          if (result.status === "unknown") setError(result.detail);
          else setNotice(t("{status} ChatGPT trên Chrome.", { status: t(loginStatusLabel(result.status)) }));
        }}
        setupApiProvider={changeSettings} />}
      {settingsOpen && (
        <SettingsModal
          settings={settings}
          boot={boot}
          scanLogin={scanChatGPTLogin}
          close={() => setSettingsOpen(false)}
          save={async (values) => {
            await changeSettings(values);
            setSettingsOpen(false);
            setNotice("Đã lưu cài đặt");
            refresh().catch(e => setError(e.message));
          }}
          run={(kind) =>
            action(() => post("/conversations/" + cid + "/jobs", { kind }))
          }
          canRun={!!cid && !busyJob}
        />
      )}
      {promptKind && (
        <PromptModal
          api={api}
          post={post}
          kind={promptKind}
          selected={promptKind === "chat" ? chatConfig.prompt : summaryPrompt}
          close={() => setPromptKind(null)}
          done={(name) =>
            action(async () => {
              if (promptKind === "chat") setChatDraft((old) => ({ ...old, prompt: name }));
              else setSummaryOption("prompt", name);
              setPromptKind(null);
            })
          }
        />
      )}
    </div>
  );
}

function Attachments({ message, cid }) {
  const files = [
    ...(message.files || []),
    ...(message.attachment ? [message.attachment] : []),
  ];
  return <AttachmentList cid={cid} className="attachments"
    files={[...new Set(files)].map((path) => ({ path, name: path.split(/[\\/]/).at(-1) }))} />;
}

function SettingsModal({ settings, boot, close, save, scanLogin, run, canRun }) {
  const { t } = useLocale();
  const webEngines = webTranslationEngines;
  const baseline = useRef(settings);
  const [draft, setDraft] = useState({ ...settings });
  const [apiKeys, setApiKeys] = useState({});
  const [routerModels, setRouterModels] = useState([]);
  const [loadingModels, setLoadingModels] = useState(false), [modelsError, setModelsError] = useState("");
  const [saving, setSaving] = useState(false), [saveError, setSaveError] = useState("");
  const [checkingLogin, setCheckingLogin] = useState(false), [loginDetail, setLoginDetail] = useState("");
  const chatgptAllowed = settings.chatgpt_login_status === "signed_in";
  const provider = draft.llm_provider || "chatgpt";
  const apiProvider = apiProviderInfo(provider);
  const { value: apiKey = "", remove: removeApiKey = false } = apiKeys[provider] ?? {};
  const savedApiKey = settings[`${provider}_key_saved`];
  const editApiKey = (value, remove = false) =>
    setApiKeys(old => ({ ...old, [provider]: { value, remove } }));
  const apiKeyField = apiProvider && (
    <Field label={t(apiProvider.keyLabel)}>
      <input aria-label={t(apiProvider.keyLabel)} type="password" autoComplete="new-password" maxLength={512}
        value={apiKey} disabled={saving}
        placeholder={savedApiKey ? t("Đã lưu khóa · nhập để thay") : t("Nhập API key")}
        onChange={e => editApiKey(e.target.value)} />
    </Field>
  );
  const set = (key, value) => setDraft((old) => ({ ...old, [key]: value }));
  async function loadModels() {
    setLoadingModels(true);
    setModelsError("");
    try { setRouterModels(await api("/openrouter/models")); }
    catch (err) { setModelsError(err.message); }
    finally { setLoadingModels(false); }
  }
  async function checkLogin() {
    setCheckingLogin(true);
    setLoginDetail("");
    try {
      const result = await scanLogin();
      if (!chatgptAllowed || result.status !== "signed_in") {
        const source = result.settings.web_capture_source;
        baseline.current = { ...baseline.current, web_capture_source: source };
        set("web_capture_source", source);
      }
      setLoginDetail(result.detail);
    } catch (err) {
      setLoginDetail(err.message);
    } finally {
      setCheckingLogin(false);
    }
  }
  async function submitSettings() {
    setSaving(true);
    setSaveError("");
    try {
      const changes = Object.fromEntries(Object.entries(draft).filter(([key, value]) =>
        !key.endsWith("_key_saved") && value !== baseline.current[key] && (key !== "web_capture_source" || chatgptAllowed)));
      for (const [name, { value, remove }] of Object.entries(apiKeys)) {
        if (value.trim() || remove) changes[`${name}_api_key`] = remove ? "" : value.trim();
      }
      await save(changes);
    } catch (err) {
      setSaveError(err.message);
    } finally {
      setSaving(false);
    }
  }
  const input = (key, label, type = "text") => (
    <Field label={t(label)} key={key}>
      <input
        type={type}
        value={draft[key] ?? ""}
        onChange={(e) =>
          set(key, type === "number" ? +e.target.value : e.target.value)
        }
      />
    </Field>
  );
  return (
    <div className="modal-backdrop">
      <section className="modal">
        <div className="modal-head">
          <div>
            <span className="eyebrow">{t("SHARED PREFERENCES")}</span>
            <h2>{t("Settings")}</h2>
          </div>
          <Button icon={X} onClick={close} disabled={saving || checkingLogin} aria-label={t("Close settings")} />
        </div>
        <div className="modal-body">
          <h3>{t("Nhà cung cấp LLM")}</h3>
          <LLMProviderField provider={provider} disabled={saving}
            setProvider={(value) => set("llm_provider", value)} />
          {provider === "openrouter" && <>
            <div className="form-grid">
              {apiKeyField}
              <Field label={t("Mô hình OpenRouter")}>
                <div className="inline">
                  <input aria-label={t("Mô hình OpenRouter")} list="openrouter-models" spellCheck={false}
                    value={draft.openrouter_model ?? ""} disabled={saving}
                    onChange={(e) => set("openrouter_model", e.target.value)} />
                  <datalist id="openrouter-models">
                    {routerModels.map(({ id, name }) => <option key={id} value={id}>{name}</option>)}
                  </datalist>
                  <Button type="button" icon={RefreshCw} disabled={saving || loadingModels} onClick={loadModels}>
                    {loadingModels ? t("Đang tải…") : t("Tải model")}
                  </Button>
                </div>
              </Field>
            </div>
            {modelsError && <p role="status">{t(modelsError)}</p>}
          </>}
          {(provider === "cloudflare" || provider === "groq") && (
            <div className="form-grid">
              {provider === "cloudflare" && <Field label={t("Cloudflare Account ID")}>
                <input aria-label={t("Cloudflare Account ID")} autoComplete="off" spellCheck={false} maxLength={32}
                  value={draft.cloudflare_account_id ?? ""} disabled={saving}
                  onChange={e => set("cloudflare_account_id", e.target.value)} />
              </Field>}
              {apiKeyField}
              <LLMModelField provider={provider} options={settings.api_model_choices?.[provider]}
                model={draft[`${provider}_model`]} setModel={value => set(`${provider}_model`, value)} disabled={saving} />
            </div>
          )}
          {provider === "ollama" && <OllamaSettings url={draft.ollama_base_url ?? ""} model={draft.ollama_model ?? ""}
            disabled={saving} onChange={set} loadModels={loadOllamaModels} />}
          {apiProvider && <>
            {savedApiKey && <Toggle label={provider === "openrouter" ? t("Xóa API key đã lưu") : t("Xóa {keyLabel} đã lưu", { keyLabel: t(apiProvider.keyLabel) })}
              checked={removeApiKey} disabled={saving} onChange={remove => editApiKey("", remove)} />}
            <p className="muted">{apiProvider.label}{" "}{t("chỉ nhận văn bản trong app. Lưu")}{" "}{t(apiProvider.credentials)}{" "}{t("để sử dụng các tab hỏi đáp.")}</p>
          </>}
          <h3>{t("Tài khoản ChatGPT")}</h3>
          <div className="form-grid">
            <ChatGPTPlanField plan={draft.chatgpt_plan} setPlan={plan => set("chatgpt_plan", plan)} disabled={saving} />
            <div className="field">
              <span>{t("Đăng nhập ChatGPT")}</span>
              <div className="inline">
                <strong role="status">{checkingLogin ? t("Đang kiểm tra…") : t(loginStatusLabel(settings.chatgpt_login_status))}</strong>
                <button type="button" onClick={checkLogin} disabled={saving || checkingLogin}>{t("Kiểm tra trên Chrome")}</button>
              </div>
            </div>
          </div>
          {loginDetail && <p className="muted" role="status">{t(loginDetail)}</p>}
          {!chatgptAllowed ? <SignedOutNotice /> : draft.chatgpt_plan === "free" && <FreeAttachmentNotice setup />}
          <h3>{t("Giao diện web")}</h3>
          <Field label={t("Ngôn ngữ giao diện")}>
            <select value={draft.web_language ?? "vi"} onChange={e => set("web_language", e.target.value)} disabled={saving}>
              <option value="vi">{t("Tiếng Việt")}</option>
              <option value="en">{t("Tiếng Anh")}</option>
            </select>
          </Field>
          <Field label={t("Chế độ hiển thị")}>
            <select aria-label={t("Chế độ hiển thị")} value={draft.web_theme || "light"} onChange={(e) => set("web_theme", e.target.value)}>
              <option value="light">{t("Sáng")}</option>
              <option value="dark">{t("Tối")}</option>
            </select>
          </Field>
          <h3>{t("Nguồn transcript")}</h3>
          <Field label={t("Chọn một nguồn")}>
            <select aria-label={t("Nguồn transcript trong Settings")} value={!chatgptAllowed ? "windows" : draft.web_capture_source || "windows"}
              disabled={boot.capture.active} onChange={(e) => set("web_capture_source", e.target.value)}>
              <option value="windows">Windows Live Captions</option>
              <option value="chatgpt" disabled={!chatgptAllowed}>{t("ChatGPT · Micro (Dictate)")}</option>
            </select>
          </Field>
          {boot.capture.active && <p className="muted">{t("Bấm Pause và chờ chốt transcript trước khi đổi cấu hình thu âm.")}</p>}
          {draft.web_capture_source === "chatgpt" && chatgptAllowed ? <section className="livecaptions-settings">
            <h3>{t("Thu âm realtime bằng ChatGPT")}</h3>
            <p>{t("ChatGPT dùng micro được chọn trong Chrome và xử lý âm thanh trên máy chủ. Nguồn này không tự thu âm thanh hệ thống như Windows Live Captions.")}</p>
            <p>{t("Một tab ChatGPT nghe liên tục. App đọc chữ đang cập nhật trong ô nhập; phần đang nói hiện ngay và phần ổn định được lưu vào transcript, đồng thời dùng cho dịch.")}</p>
            <p>{t("Tab thu âm không nhận câu hỏi từ app. Pause lưu phần chữ cuối, dừng micro và đóng tab thu âm.")}</p>
          </section> : <LiveCaptionsSettings api={api} warning={boot.capture.warning} />}
          <h3>{t("Translation")}</h3>
          {!webEngines.includes(draft.translation_engine) && <p className="muted">
            {t("Phương thức đã lưu đang được ẩn trên bản web. Chọn phương thức dịch bên dưới rồi lưu để chuyển sang dùng.")}
          </p>}
          <div className="form-grid">
            <Field label={t("Engine")}>
              <select
                aria-label={t("Phương thức dịch")}
                value={webEngines.includes(draft.translation_engine) ? draft.translation_engine : ""}
                onChange={(e) => {
                  const engine = e.target.value;
                  set("translation_engine", engine);
                  if (engine === "ollama") set("translation_partial", true);
                }}
              >
                {!webEngines.includes(draft.translation_engine) && <option value="" disabled>{t("Chọn phương thức dịch")}</option>}
                {Object.entries(boot.engines).filter(([k]) => webEngines.includes(k)).map(([k, v]) => (
                  <option key={k} value={k}>
                    {t(v)}
                  </option>
                ))}
              </select>
            </Field>
            {draft.translation_engine === "chrome" && input("translation_batch_size", "Số câu mỗi nhóm", "number")}
            {draft.translation_engine === "chrome" && input(
              "translation_batch_timeout",
              "Thời gian chờ nhóm (giây)",
              "number",
            )}
          </div>
          {supportsLiveTranslation(draft.translation_engine) && <Toggle
            label={t("Dịch ngay khi đang nói")}
            checked={draft.translation_partial}
            onChange={(v) => set("translation_partial", v)}
          />}
          {draft.translation_engine === "ollama" && <>
            {provider !== "ollama" && <OllamaSettings url={draft.ollama_base_url ?? ""} model={draft.ollama_model ?? ""}
              disabled={saving} onChange={set} loadModels={loadOllamaModels} />}
            <Field label={t("Prompt dịch Ollama")}>
              <textarea aria-label={t("Prompt dịch Ollama")} rows={3} maxLength={4000} disabled={saving} value={draft.translation_ollama_prompt ?? ""}
                onChange={(e) => set("translation_ollama_prompt", e.target.value)} />
            </Field>
            <p className="muted">{t("Giữ")}{" "}{t("{source}")}{" "}{t("và")}{" "}{t("{target}")}{" "}{t("trong prompt. App gửi từng đoạn ngắn và dùng vài lượt dịch gần nhất để giữ nhất quán thuật ngữ.")}</p>
          </>}
          {draft.translation_engine === "google_web" && <p className="muted">
            {t("Không cần API key. App tự mở hoặc dùng lại tab Google Translate trong Chrome 9222, nối chữ mới vào cuối ô nguồn và đồng bộ trực tiếp ô dịch về app. Khi Google sửa câu, phần dịch đang chạy trong app cũng cập nhật theo; các phần của tab đã đầy được giữ lại. Gửi cả chữ đang nói, không đợi chốt câu. Mỗi lần Start / Continue chỉ dịch nội dung mới từ lần đó, không gửi lại lịch sử transcript; bản dịch cũ vẫn được lưu và hiển thị. Không xóa nguồn trong tab, không thay phần dịch đã hiển thị. Nội dung được lưu vào database. Khi tab đạt 5.000 ký tự, app mở tab tiếp theo. Sau khi đã lấy và lưu bản dịch, app đóng các tab dịch cũ do app quản lý; nội dung vẫn còn trong app và database.")}
          </p>}
          {webEngines.includes(settings.translation_engine) && <div className="inline">
            <Button disabled={!canRun} onClick={() => run("translation-test")}>
              {t("Test saved configuration")}
            </Button>
          </div>}
          <h3>Voca</h3>
          <div className="form-grid">
            {input("voca_api_key", "Voca API key", "password")}
            <VocaCollectionPicker api={api}
              apiKey={draft.voca_api_key === settings.voca_api_key ? settings.voca_api_key : ""}
              collectionId={draft.voca_collection_id ?? ""} saving={saving}
              onChange={(value) => set("voca_collection_id", value)} />
          </div>
          <h3>{t("Caption overlay")}</h3>
          <div className="form-grid">
            {input("overlay_font_size", "Cỡ chữ", "number")}
            {input("overlay_lines", "Số dòng", "number")}
            {input("overlay_alpha", "Độ đậm nền (0.1–1)", "number")}
          </div>
          <Toggle
            label={t("Hiện bản dịch realtime trong popup transcript")}
            checked={draft.overlay_show_translation}
            onChange={(v) => set("overlay_show_translation", v)}
          />
          <Toggle
            label={t("Nền trong suốt")}
            checked={draft.overlay_transparent}
            onChange={(v) => set("overlay_transparent", v)}
          />
          <Toggle
            label={t("Click-through")}
            checked={draft.overlay_click_through}
            onChange={(v) => set("overlay_click_through", v)}
          />
        </div>
        <div className="modal-foot">
          {saveError ? <span role="alert">{t(saveError)}</span> : <span>{t("Cài đặt dùng chung với native app")}</span>}
          <Button className="primary" disabled={saving || checkingLogin} onClick={submitSettings}>
            {saving ? t("Đang lưu…") : t("Save settings")}
          </Button>
        </div>
      </section>
    </div>
  );
}

const realtimePopupCid = new URLSearchParams(window.location.search).get('realtime_popup');
createRoot(document.getElementById("root")).render(
  <LocaleProvider>
    {realtimePopupCid ? <RealtimePopup cid={realtimePopupCid} api={api} post={post} /> : <App />}
  </LocaleProvider>,
);
