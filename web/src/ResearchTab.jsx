import { useLocale } from "./locale";
import React, { useEffect, useRef, useState } from "react";
import { createPortal, flushSync } from "react-dom";
import RecopyAnswer from "./RecopyAnswer";
import QuestionText from "./QuestionText";
import { copyText } from "./copyText";
import { apiProviderInfo } from "./llmProviders";
import {
  GitBranch,
  Plus,
  RefreshCw,
  X,
  Check,
  ChevronRight,
  Copy,
  Search,
  LoaderCircle,
  Maximize2,
  Minimize2,
  Eye,
  EyeOff,
  Trash2,
  Highlighter,
  ExternalLink,
  LocateFixed,
} from "lucide-react";
import "./research.css";
import ResearchGraph from "./ResearchGraph";
import ResearchSplit from "./ResearchSplit";
import BranchComposer from "./BranchComposer";
import ManualBranchComposer from "./ManualBranchComposer";
import ResponseSource from "./ResponseSource";
import BranchMarks from "./BranchMarks";
import ChildLinkPicker from "./ChildLinkPicker";
import AttachmentList from "./AttachmentList";
import AnswerExportLinks from "./AnswerExportLinks";
import NameModal from "./NameModal";
import { selectedReadingMark, readingMarkRange, scrollToReadingMark } from "./readingMark";

const labels = {
  done: "Đã trả lời",
  queued: "Đang chờ",
  working: "Đang trả lời",
  error: "Lỗi",
  cancelled: "Đã hủy",
  interrupted: "Bị gián đoạn",
};
const statusOf = (n) => (n.understood ? "Đã hiểu" : labels[n.status]);
function ReaderAction({ icon: Icon, label, title = label, ...props }) {
  return <button type="button" aria-label={label} title={title} {...props}>
    <Icon size={15} aria-hidden="true" />
  </button>;
}
function readSaved(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}
function pathTo(nodes, id) {
  const map = new Map(nodes.map((n) => [n.id, n])),
    path = [],
    seen = new Set();
  while (map.has(id) && !seen.has(id)) {
    seen.add(id);
    const n = map.get(id);
    path.unshift(n);
    id = n.parent_id;
  }
  return path;
}

export default function ResearchTab({
  cid,
  api,
  post,
  Md,
  settings,
  chatgptAllowed = true,
  llmProvider,
  switchResearchToChatGPT,
  prompts,
  refreshPrompts,
  chatAttach,
  chromeTabs,
  scanTabs,
  loadingTabs,
  focus,
  goChat,
  readingFocus = false,
  uiDefaults,
  settingsSlot,
  settingsOnly,
  showHidden,
  setShowHidden,
}) {
  const { t } = useLocale();
  const storageKey = "rtc-research-" + cid;
  const [nodes, setNodes] = useState([]),
    [selected, setSelected] = useState(() => readSaved(storageKey, ""));
  const selectedRef = useRef(selected);
  const [openRevision, setOpenRevision] = useState(0);
  const scrolledOpening = useRef("");
  selectedRef.current = selected;
  const [detail, setDetail] = useState(null),
    [error, setError] = useState(""),
    [notice, setNotice] = useState("");
  const [query, setQuery] = useState("");
  const [hoveredChildren, setHoveredChildren] = useState([]);
  const [changingBranch, setChangingBranch] = useState(false);
  const [savingMark, setSavingMark] = useState(false);
  const [openingNode, setOpeningNode] = useState("");
  const openingRef = useRef(false);
  const [researchView, setResearchView] = useState(uiDefaults?.research_view ?? "split");
  const graphExpanded = researchView === "graph";
  const readerExpanded = researchView === "answer";
  const [menu, setMenu] = useState(null),
    [draft, setDraft] = useState(null);
  const [preparingDraft, setPreparingDraft] = useState(false);
  const [capturingAnswer, setCapturingAnswer] = useState(false);
  const [linkSelection, setLinkSelection] = useState(null);
  const [renaming, setRenaming] = useState(null);
  const answer = useRef(null),
    contextButton = useRef(null),
    focusSeen = useRef(null);
  const base = "/conversations/" + cid + "/research";
  const selectedMeta = nodes.find((n) => n.id === selected);
  const visibleNodes = nodes.filter((n) => showHidden || !n.hidden);
  const roots = visibleNodes.filter((n) => !n.parent_id);
  const rootId = selectedMeta?.root_id || roots.at(-1)?.id;
  const treeNodes = visibleNodes.filter((n) => n.root_id === rootId);
  const trail = pathTo(nodes, selected);
  const apiProvider = apiProviderInfo(llmProvider);
  const browserAllowed = settings.chatgpt_login_status === "signed_in";
  const currentTab = settings.chatgpt_selected_tab || "";
  const currentDefaults = () => ({
    selected_tab: currentTab,
    prompt: settings.chat_prompt || prompts.at(-1) || "",
    power: settings.chat_chatgpt_power ?? -1,
    attach_transcript: !!chatAttach,
    attach_history: !!settings.chat_attach_history,
    max_lines: settings.chat_max_lines ?? 300,
    screenshot: !!settings.chat_screenshot,
    new_chat: false,
    ancestor_depth: 0,
  });

  function select(id, all = nodes) {
    setHoveredChildren([]);
    selectedRef.current = id;
    setSelected(id);
    setOpenRevision((value) => value + 1);
    localStorage.setItem(storageKey, JSON.stringify(id));
    setMenu(null);
    setLinkSelection(null);
  }
  async function refresh() {
    const list = await api(base);
    setNodes(list);
    let id = selectedRef.current;
    if (!list.some((n) => n.id === id && (showHidden || !n.hidden))) {
      id = list.filter((n) => !n.parent_id && (showHidden || !n.hidden)).at(-1)?.id || "";
      select(id, list);
    }
    if (id) {
      try {
        const value = await api(base + "/" + id);
        if (selectedRef.current === id) setDetail(value);
      } catch (e) {
        if (selectedRef.current === id) throw e;
      }
    } else setDetail(null);
  }
  useEffect(() => {
    let live = true,
      timer;
    const poll = async () => {
      try {
        await refresh();
      } catch (e) {
        if (live) setError(e.message);
      }
      if (live) timer = setTimeout(poll, 1000);
    };
    poll();
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [cid, showHidden]);
  useEffect(() => {
    setDetail(null);
    if (selected)
      api(base + "/" + selected)
        .then((value) => {
          if (selectedRef.current === selected) setDetail(value);
        })
        .catch((e) => { if (selectedRef.current === selected) setError(e.message); });
  }, [selected]);
  useEffect(() => {
    if (
      focus?.id &&
      focusSeen.current !== focus.nonce &&
      nodes.some((n) => n.id === focus.id)
    ) {
      focusSeen.current = focus.nonce;
      if (nodes.find((n) => n.id === focus.id)?.hidden) setShowHidden(true);
      select(focus.id);
    }
  }, [focus, nodes]);
  useEffect(() => {
    if (!menu) return;
    contextButton.current?.focus();
    const close = () => setMenu(null);
    const key = (e) => {
      if (e.key === "Escape") close();
    };
    window.addEventListener("click", close);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("click", close);
      window.removeEventListener("keydown", key);
    };
  }, [menu]);
  useEffect(() => {
    if (!notice) return;
    const timer = setTimeout(() => setNotice(""), 2500);
    return () => clearTimeout(timer);
  }, [notice]);

  async function action(fn) {
    setError("");
    try {
      await fn();
      await refresh();
    } catch (e) {
      setError(e.message);
    }
  }
  async function openChatGPT(node) {
    if (!browserAllowed) return;
    if (openingRef.current) return;
    openingRef.current = true;
    setOpeningNode(node.id);
    setError("");
    setNotice("");
    try {
      const result = await post(base + "/" + node.id + "/open-chatgpt", {});
      setNotice(t("Đã mở ChatGPT và cuộn tới câu trả lời thứ {position}.", { position: result.response_position }));
    } catch (e) {
      setError(e.message);
    } finally {
      openingRef.current = false;
      setOpeningNode("");
    }
  }
  async function changeBranch(node, operation) {
    if (changingBranch) return;
    const ids = new Set([node.id]);
    let size;
    do {
      size = ids.size;
      nodes.forEach((n) => { if (ids.has(n.parent_id)) ids.add(n.id); });
    } while (size !== ids.size);
    if (operation === "delete" && !window.confirm(
      t("Xóa vĩnh viễn “{title}” và {count} node con? Câu trả lời và ảnh của nhánh sẽ bị xóa. Lịch sử Chat gốc vẫn được giữ.", { title: node.title, count: ids.size - 1 }),
    )) return;
    setChangingBranch(true);
    await action(async () => {
      if (operation === "delete") {
        await api(base + "/" + node.id, { method: "DELETE" });
        select(node.parent_id || "");
      } else {
        await api(base + "/" + node.id + "/visibility", {
          method: "PUT", body: { hidden: operation === "hide" },
        });
        if (operation === "hide" && !showHidden) select(node.parent_id || "");
      }
      setNotice(operation === "delete" ? "Đã xóa nhánh và các node con." : operation === "hide"
        ? "Đã ẩn nhánh. Bật Hiện node đã ẩn để khôi phục." : "Đã hiện lại nhánh và các node con.");
    });
    setChangingBranch(false);
  }
  function createDraft(excerpt = "", mark = selectedReadingMark(answer.current)) {
    if (preparingDraft || capturingAnswer) return;
    if (detail?.status !== "done" || detail.id !== selectedRef.current) return;
    if (mark && !excerpt) excerpt = window.getSelection()?.toString().trim() || mark.text.trim();
    if (excerpt.length > 20000 || (mark && mark.text.length > 20000)) {
      setMenu(null);
      setError("Chọn một đoạn ngắn hơn 20.000 ký tự để tạo nhánh.");
      return;
    }
    setMenu(null);
    setError("");
    setDraft({ parent: detail, excerpt, parent_reading_mark: mark, question: excerpt });
  }

  async function prepareAiDraft(switchToChatGPT) {
    if (!chatgptAllowed || preparingDraft || !draft) return;
    const { parent, excerpt } = draft;
    const attachAnswerCapture = !!excerpt && (!apiProvider || switchToChatGPT) && settings.chatgpt_plan !== "free";
    // Dismiss the mode picker and floating controls before capturing the pane.
    flushSync(() => {
      setPreparingDraft(true);
      setCapturingAnswer(attachAnswerCapture);
    });
    setError("");
    try {
      if (switchToChatGPT) {
        await switchResearchToChatGPT();
        if (selectedRef.current !== parent.id) {
          setDraft(null);
          return;
        }
      }
      const capture = attachAnswerCapture
        ? post(`${base}/${parent.id}/capture-answer`)
          .then(file => ({ files: [file] }), e => ({ captureError: e.message }))
        : {};
      const [saved, attachment] = await Promise.all([api("/research/defaults"), capture]);
      if (selectedRef.current !== parent.id) {
        setDraft(null);
        return;
      }
      const config = { ...currentDefaults(), ...saved };
      // Let the user pick a tab even if a previous branch saved automatic creation.
      if (switchToChatGPT) config.tab_mode = "existing";
      // A removed or failed pane capture should not be replaced by a desktop shot.
      if (excerpt) config.screenshot = false;
      setDraft({
        ...draft,
        ancestors: pathTo(nodes, parent.id),
        config,
        ...attachment,
      });
    } catch (e) {
      setDraft(null);
      setError(e.message);
    } finally {
      setCapturingAnswer(false);
      setPreparingDraft(false);
    }
  }

  async function savedManualChild() {
    window.getSelection()?.removeAllRanges();
    setDraft(null);
    setNotice("Đã lưu node con.");
    try {
      await refresh();
    } catch (e) {
      setError(e.message);
    }
  }
  async function saveReadingMark(clear = false) {
    if (savingMark || detail?.id !== selected || detail.status !== "done") return;
    const mark = clear ? null : selectedReadingMark(answer.current);
    if (!clear && !mark) {
      setNotice("Bôi đen đoạn đã đọc tới, rồi bấm Đánh dấu.");
      return;
    }
    setSavingMark(true);
    await action(async () => {
      await api(base + "/" + detail.id + "/reading-mark", { method: "PUT", body: { mark } });
      window.getSelection()?.removeAllRanges();
      setNotice(clear ? "Đã bỏ dấu." : "Đã tô vàng và lưu dấu đọc của node này.");
    });
    setSavingMark(false);
  }
  function selectionMenu(e) {
    const selection = window.getSelection();
    if (
      detail?.status !== "done" ||
      !selection ||
      selection.isCollapsed ||
      !answer.current?.contains(selection.anchorNode) ||
      !answer.current?.contains(selection.focusNode)
    )
      return;
    const excerpt = selection.toString().trim();
    if (!excerpt) return;
    e.preventDefault();
    setMenu({
      x: Math.max(8, Math.min(e.clientX, window.innerWidth - 282)),
      y: Math.max(8, Math.min(e.clientY, window.innerHeight - 170)),
      excerpt,
      mark: selectedReadingMark(answer.current),
    });
  }
  const reading = detail?.id === selected && (showHidden || !detail.hidden) ? detail : null;
  useEffect(() => {
    const range = readingMarkRange(answer.current, reading?.reading_mark);
    if (range) {
      const highlight = new Highlight(range);
      highlight.priority = 1;
      CSS.highlights.set("rtc-reading-mark", highlight);
    }
    else CSS.highlights.delete("rtc-reading-mark");
    return () => CSS.highlights.delete("rtc-reading-mark");
  }, [reading?.id, reading?.answer, reading?.reading_mark]);
  useEffect(() => {
    if (!reading || reading.status !== "done") return;
    const opening = `${cid}:${reading.id}:${openRevision}`;
    if (scrolledOpening.current === opening) return;
    let cancelled = false;
    let frame = requestAnimationFrame(() => {
      // Math/web fonts can change the mark's position just after a reload.
      document.fonts.ready.then(() => {
        if (cancelled) return;
        frame = requestAnimationFrame(() => {
          if (!answer.current?.closest(".research-reading")?.clientHeight) return;
          scrolledOpening.current = opening;
          scrollToReadingMark(answer.current, reading.reading_mark);
        });
      });
    });
    return () => { cancelled = true; cancelAnimationFrame(frame); };
  }, [cid, openRevision, reading?.id, reading?.status, reading?.answer, reading?.reading_mark,
      graphExpanded, readerExpanded, readingFocus]);

  return (
    <section className="research">
      {settingsSlot && createPortal(
        <fieldset className="options" aria-label={t("Hiển thị nhánh")}>
          <label className="toggle">
            <input type="checkbox" checked={showHidden} onChange={(e) => setShowHidden(e.target.checked)} />
            {t("Hiện node đã ẩn (")}{nodes.filter((n) => n.hidden).length}{t(")")}
          </label>
        </fieldset>, settingsSlot)}
      {error && (
        <div role="alert" className="alert">
          {t(error)}
          <button aria-label={t("Đóng lỗi nghiên cứu")} onClick={() => setError("")}>
            <X size={14} />
          </button>
        </div>
      )}
      {notice && (
        <div className="research-notice" role="status">
          {t(notice)}
        </div>
      )}
      {!roots.length ? (
        <div className="research-welcome">
          <GitBranch size={42} />
          <h3>{t("Một câu trả lời. Nhiều hướng tìm hiểu.")}</h3>
          <p>
            {t("Ở tab Chat hoặc Chat realtime, bấm “Nghiên cứu theo nhánh” dưới câu trả lời. Sau đó bôi đen một khái niệm và chuột phải để tạo nhánh con.")}
          </p>
          <button className="primary" onClick={goChat}>
            {t("Mở Chat")}
          </button>
        </div>
      ) : (
        <ResearchSplit view={readingFocus ? "answer" : researchView} graph={
          <div className="research-graph">
            <div className="research-heading">
              <GitBranch size={21} />
              <div>
                <h2>{t("Nghiên cứu theo nhánh")}</h2>
                <span>
                  {treeNodes.filter((n) => n.understood).length}/{treeNodes.length}{" "}
                  {t("node đã hiểu ·")}{" "}
                  {
                    nodes.filter((n) => ["queued", "working"].includes(n.status))
                      .length
                  }{" "}
                  {t("đang xử lý")}
                </span>
              </div>
            </div>
            <div className="research-map-toolbar">
              <select
                aria-label={t("Cây nghiên cứu")}
                value={rootId || ""}
                onChange={(e) => select(e.target.value)}
              >
                {roots.map((n) => (
                  <option key={n.id} value={n.id}>
                    {n.hidden ? t("[Ẩn] ") : ""}{n.title}
                  </option>
                ))}
              </select>
              <div className="research-search">
                <Search size={14} />
                <input
                  aria-label={t("Tìm node")}
                  placeholder={t("Tìm khái niệm…")}
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
              </div>
              {query && (
                <div className="research-search-results">
                  {visibleNodes
                    .filter((n) =>
                      (n.question + " " + n.excerpt)
                        .toLowerCase()
                        .includes(query.toLowerCase()),
                    )
                    .slice(0, 20)
                    .map((n) => (
                      <button
                        key={n.id}
                        onClick={() => {
                          select(n.id);
                          setQuery("");
                        }}
                      >
                        {n.title}
                        <small>{t(statusOf(n))}</small>
                      </button>
                    ))}
                </div>
              )}
            </div>
            <ResearchGraph
              key={rootId}
              nodes={treeNodes}
              rootId={rootId}
              selected={selected}
              highlightedIds={hoveredChildren}
              onSelect={(id) => {
                select(id);
                setResearchView(view => view === "graph" ? "split" : view);
              }}
              statusOf={statusOf}
              onOpenChatGPT={browserAllowed ? openChatGPT : undefined}
              openingNode={openingNode}
              api={api}
              base={base}
              expanded={graphExpanded}
              visible={!settingsOnly}
              settingsSlot={settingsSlot}
              onExpand={() => setResearchView(graphExpanded ? "split" : "graph")}
            />
          </div>
        }>
          <div className="research-reader">
            <div className="research-breadcrumb">
              {trail.map((n, i) => (
                <React.Fragment key={n.id}>
                  {i > 0 && <ChevronRight size={11} />}
                  <button title={n.title} onClick={() => select(n.id)}>
                    {i === 0 ? t("Gốc") : n.title}
                  </button>
                </React.Fragment>
              ))}
            </div>
            <div className="research-reader-body">
              {reading ? (
                <div className="research-reading scroll">
                  <div className="research-node-actions">
                    <button type="button" disabled={changingBranch} onClick={() => changeBranch(reading, reading.hidden ? "show" : "hide")}
                      title={t("Áp dụng cho node này và toàn bộ node con")}>
                      {reading.hidden ? <Eye size={13} /> : <EyeOff size={13} />}
                      {reading.hidden ? t("Hiện lại nhánh") : t("Ẩn nhánh")}
                    </button>
                    <button type="button" disabled={changingBranch} onClick={() => changeBranch(reading, "delete")}
                      title={t("Xóa node này và toàn bộ node con")}>
                      <Trash2 size={13} />{t("Xóa nhánh")}
                    </button>
                    <button type="button" title={t("Đổi tên node")}
                      onClick={() => setRenaming({ id: reading.id, title: reading.title })}>
                      {t("Đổi tên")}
                    </button>
                    {(reading.status !== "done" || reading.hidden) && <span className={"research-status " + reading.status}>
                      {reading.status !== "done" ? t(labels[reading.status]) : null}
                      {reading.hidden ? t(reading.status === "done" ? "Đã ẩn" : " · Đã ẩn") : null}
                    </span>}
                  </div>
                  <div className="research-response-source">
                    <p className="research-response-tab" title={reading.response_tab_title || ""}>
                      {reading.config?.manual ? <strong>{t("Node tạo thủ công")}</strong> : reading.config?.llm
                        ? <strong>{apiProviderInfo(reading.config.llm.provider)?.label} · {reading.config.llm.model}</strong>
                        : <>{t("Tab ChatGPT trả lời:")}{" "}<strong>{reading.response_tab_title || t("Chưa có tên tab được lưu")}</strong></>}
                    </p>
                    {((!reading.config?.manual && !reading.config?.llm) || reading.response_conversation_url) && <button type="button" onClick={() => openChatGPT(reading)}
                      disabled={!browserAllowed || !!openingNode || reading.status !== "done" || !reading.response_conversation_url || !reading.response_position}
                      title={reading.response_conversation_url && reading.response_position
                        ? t("Mở tab mới và cuộn tới câu trả lời thứ {response_position}", { response_position: reading.response_position })
                        : t("Bổ sung link và số thứ tự câu trả lời trong Nguồn ChatGPT")}>
                      {openingNode === reading.id ? <LoaderCircle className="spin" size={13} /> : <ExternalLink size={13} />}
                      {openingNode === reading.id ? t("Đang mở…") : t("Mở trên ChatGPT")}
                    </button>}
                  </div>
                  {!reading.config?.llm && <ResponseSource key={reading.id} response={reading} chatgptAllowed={browserAllowed} onSave={!["queued", "working"].includes(reading.status) ? async (values) => {
                    await api(base + "/" + reading.id + "/source", { method: "PUT", body: values });
                    await refresh();
                  } : undefined} />}
                  <div className="research-question">
                    <small>{t("CÂU HỎI")}</small>
                    <h3><QuestionText text={reading.question} /></h3>
                    {!!reading.attachments?.length && <div className="research-attachments">
                      <small>{t("ĐÍNH KÈM KHI HỎI (")}{reading.attachments.length}{t(")")}</small>
                      <AttachmentList key={reading.id} files={reading.attachments} cid={cid} className="attachments"
                        getUrl={(file) => `/api${base}/${reading.id}/attachments/${file.position}`} />
                    </div>}
                  </div>
                  {reading.excerpt && (
                    <details className="research-excerpt">
                      <summary>{t("Đoạn trích từ node cha")}</summary>
                      <blockquote>{reading.excerpt}</blockquote>
                    </details>
                  )}
                  <label className="toggle research-understood">
                    <input type="checkbox" checked={reading.understood} disabled={reading.status !== "done"}
                      onChange={(e) => {
                        const understood = e.target.checked;
                        setDetail((old) => ({ ...old, understood }));
                        action(() => api(base + "/" + reading.id, { method: "PATCH", body: { understood } }));
                      }} />
                    {t("Đã hiểu")}
                  </label>
                  <div
                    ref={answer}
                    className="research-answer"
                    data-research-node={reading.id}
                    onContextMenu={selectionMenu}
                  >
                    {reading.answer ? (
                      <Md text={reading.markdown} />
                    ) : reading.partial ? (
                      <>
                        <small className="muted">
                          {reading.status === "working" ? t("Câu trả lời đang được tạo") : t("Nội dung đã nhận trước khi dừng")}
                        </small>
                        <pre className="research-stream">{reading.partial}</pre>
                      </>
                    ) : (
                      <div className="research-wait">
                        {reading.status === "working" && (
                          <LoaderCircle className="spin" size={25} />
                        )}
                        <p>
                          {reading.status === "queued"
                            ? t("Đã xếp hàng. Bạn có thể tiếp tục tạo những nhánh khác.")
                            : reading.detail || t("Đang chuẩn bị…")}
                        </p>
                      </div>
                    )}
                  </div>
                  {reading.status === "done" && reading.answer.trim() && (
                    <div className="answer-actions" role="group" aria-label={t("Xuất câu trả lời")}>
                      <AnswerExportLinks url={`/api${base}/${reading.id}/export`} />
                    </div>
                  )}
                  {reading.status === "done" && <BranchMarks answerRef={answer} nodeId={reading.id}
                    content={reading.answer} marks={reading.branch_marks} onHover={setHoveredChildren}
                    onSelect={(child) => {
                      if (child.hidden) setShowHidden(true);
                      select(child.id);
                    }} />}
                  {["working", "error", "cancelled", "interrupted"].includes(
                    reading.status,
                  ) && (
                    <p className={"research-detail " + reading.status}>
                      {t(reading.detail)}
                    </p>
                  )}
                  {reading.parent_id && !reading.config?.manual && (
                    <details className="research-request">
                      <summary>{t("Tùy chỉnh đã dùng cho node này")}</summary>
                      <p>
                        {t("Power:")}{" "}
                        {t(["Giữ nguyên", "Instant", "Medium", "High"][(reading.config.power ?? -1) + 1])}{" "}
                        ·{" "}
                        {reading.config.attach_transcript
                          ? t("Có transcript")
                          : t("Không kèm transcript")}{" "}
                        ·{" "}
                        {reading.config.screenshot
                          ? t("Có ảnh chụp lúc xếp hàng")
                          : t("Không tự chụp màn hình")}
                      </p>
                      <p>
                        {t("Prompt:")}{" "}
                        {reading.config.prompt ||
                          t("Yêu cầu đã lưu từ phiên bản cũ")}{" "}
                        ·{" "}
                        {reading.config.new_chat
                          ? t("Tạo cuộc chat mới")
                          : t("Tiếp tục tab ChatGPT đã chọn")}
                      </p>
                    </details>
                  )}
                </div>
              ) : (
                <div className="research-wait">{t("Đang tải node…")}</div>
              )}
              <div className="research-reader-actions" hidden={capturingAnswer}>
                  {reading && !reading.config?.llm && (!reading.config?.manual || (reading.response_conversation_url && reading.response_position)) && <RecopyAnswer key={reading.id} compact disabled={!browserAllowed || ["queued", "working"].includes(reading.status)} onCopy={async () => {
                    await post(base + "/" + reading.id + "/recopy");
                    await refresh();
                  }} />}
                  {reading && (reading.status === "done" ? (
                    <>
                      <ReaderAction icon={Plus} className="primary" label={preparingDraft ? t("Đang chuẩn bị…") : t("Tạo nhánh con")}
                        disabled={preparingDraft} onMouseDown={(e) => e.preventDefault()} onClick={() => createDraft()} />
                      <ReaderAction icon={Copy} label={t("Copy")}
                        onClick={() =>
                          action(async () => {
                            await copyText(reading.answer);
                            setNotice("Đã copy câu trả lời");
                          })
                        }
                      />
                      <ReaderAction icon={Highlighter} label={t("Đánh dấu")} disabled={savingMark} onMouseDown={(e) => e.preventDefault()}
                        onClick={() => saveReadingMark()}
                        title={`${t("Đánh dấu")} · ${t("Bôi đen đoạn đã đọc tới rồi bấm để tô vàng. Mỗi node lưu một dấu đọc.")}`} />
                      {reading.reading_mark && <>
                        <ReaderAction icon={LocateFixed} label={t("Tới dấu")} onClick={() => scrollToReadingMark(answer.current, reading.reading_mark)} />
                        <ReaderAction icon={X} label={t("Bỏ dấu")} disabled={savingMark} onClick={() => saveReadingMark(true)} />
                      </>}
                    </>
                  ) : ["queued", "working"].includes(reading.status) ? (
                    <ReaderAction icon={X} label={reading.status === "working" ? t("Hủy chờ phản hồi") : t("Hủy xếp hàng")}
                      onClick={() =>
                        action(() => post(base + "/" + reading.id + "/cancel"))
                      }
                    />
                  ) : (
                    <ReaderAction icon={RefreshCw} label={t("Thử lại với tab đã lưu")}
                      className="primary"
                      disabled={!chatgptAllowed}
                      onClick={() =>
                        action(() => post(base + "/" + reading.id + "/retry"))
                      }
                    />
                  ))}
                  {!readingFocus && <ReaderAction
                    icon={readerExpanded ? Minimize2 : Maximize2}
                    label={readerExpanded ? t("Hiện đồ thị") : t("Mở rộng câu trả lời")}
                    aria-pressed={readerExpanded}
                    onClick={() => setResearchView(readerExpanded ? "split" : "answer")}
                  />}
              </div>
            </div>
          </div>
        </ResearchSplit>
      )}
      {menu && (
        <div
          className="research-context-menu"
          role="menu"
          style={{ left: menu.x, top: menu.y }}
        >
          <button
            ref={contextButton}
            role="menuitem"
            disabled={preparingDraft || capturingAnswer}
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => createDraft(menu.excerpt, menu.mark)}
          >
            <GitBranch size={16} />
            {t("Tạo nhánh từ đoạn đã chọn")}
          </button>
          <button role="menuitem" disabled={!menu.mark} onClick={() => {
            if (menu.excerpt.length > 20000 || menu.mark.text.length > 20000) {
              setError("Đoạn đã chọn quá dài. Hãy chọn tối đa 20.000 ký tự.");
              return;
            }
            setLinkSelection({ parentId: selected, excerpt: menu.excerpt, mark: menu.mark });
            setMenu(null);
          }}>
            <GitBranch size={16} />{t("Chọn node con để liên kết")}
          </button>
          <button role="menuitem" onMouseDown={(e) => e.preventDefault()} onClick={() => saveReadingMark()}>
            <Highlighter size={16} />{t("Đánh dấu đã đọc tới đây")}
          </button>
        </div>
      )}
      {renaming && <NameModal
        heading={t("Đổi tên node")} label={t("Tên hiển thị trên cây")} initialTitle={renaming.title} maxLength={100}
        close={() => setRenaming(null)} save={async (title) => {
          const updated = await api(`${base}/${renaming.id}`, { method: "PATCH", body: { title } });
          setNodes((old) => old.map((node) => node.id === updated.id ? { ...node, title: updated.title } : node));
          setDetail((old) => old?.id === updated.id ? { ...old, title: updated.title } : old);
        }} />}
      {linkSelection && <ChildLinkPicker selection={linkSelection} nodes={nodes}
        close={() => setLinkSelection(null)} onSave={async childId => {
          await api(`${base}/${linkSelection.parentId}/child-links/${childId}`, {
            method: "PUT", body: { excerpt: linkSelection.excerpt, mark: linkSelection.mark },
          });
          window.getSelection()?.removeAllRanges();
          setLinkSelection(null);
          setNotice("Đã lưu liên kết tới node con.");
          await refresh();
        }} />}
      {draft && !preparingDraft && (draft.config && chatgptAllowed ? (
        <BranchComposer
          key={draft.parent.id}
          draft={draft}
          apiProvider={apiProvider}
          attachmentsAllowed={!apiProvider && settings.chatgpt_plan !== "free"}
          tabs={chromeTabs}
          scanTabs={scanTabs}
          loadingTabs={loadingTabs}
          prompts={prompts}
          refreshPrompts={refreshPrompts}
          api={api}
          post={post}
          cid={cid}
          close={() => setDraft(null)}
          created={async (children) => {
            window.getSelection()?.removeAllRanges();
            setDraft(null);
            setNotice(t("Đã xếp hàng {count} nhánh", { count: children.length }) +
              (draft.parent_reading_mark ? t(" và tô vàng đoạn đã chọn ở node cha") : "") + ".");
            await refresh();
          }}
        />
      ) : (
        <ManualBranchComposer key={draft.parent.id} draft={draft} base={base} post={post}
          currentApi={browserAllowed ? apiProvider?.label : undefined}
          prepareAI={chatgptAllowed ? prepareAiDraft : undefined} close={() => setDraft(null)} created={savedManualChild} />
      ))}
    </section>
  );
}
