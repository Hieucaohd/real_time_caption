import { useEffect, useRef, useState } from "react";
import { useLocale } from "./locale";

const storageKey = "rtc-research-split";

function readRatio() {
  try {
    const ratio = Number(localStorage.getItem(storageKey));
    return ratio > 0 && ratio < 1 ? ratio : null;
  } catch {
    return null;
  }
}

function measure(handle) {
  const body = handle.parentElement;
  const style = getComputedStyle(body);
  const available = body.clientWidth - handle.offsetWidth;
  return {
    available,
    width: handle.previousElementSibling.offsetWidth,
    min: parseFloat(style.getPropertyValue("--research-graph-min")),
    max: available - parseFloat(style.getPropertyValue("--research-answer-min")),
  };
}

function ratioAt(width, { min, max, available }) {
  return Math.min(max, Math.max(min, width)) / available;
}

export default function ResearchSplit({ view, graph, children }) {
  const { t } = useLocale();
  const [ratio, setRatio] = useState(readRatio);
  const [resizing, setResizing] = useState(false);
  const divider = useRef(null);
  const drag = useRef(null);

  useEffect(() => {
    const handle = divider.current;
    if (!handle) return;
    const update = () => {
      if (!handle.offsetWidth) return;
      const { available, width, min, max } = measure(handle);
      for (const [attr, value] of Object.entries({ valuemin: min, valuemax: max, valuenow: width })) {
        handle.setAttribute(`aria-${attr}`, Math.round(value / available * 100));
      }
    };
    const observer = new ResizeObserver(update);
    observer.observe(handle.parentElement);
    observer.observe(handle.previousElementSibling);
    update();
    return () => observer.disconnect();
  }, [view]);

  function saveRatio(value) {
    setRatio(value);
    try {
      if (value === null) localStorage.removeItem(storageKey);
      else localStorage.setItem(storageKey, String(value));
    } catch { /* Resizing remains available when local storage is disabled. */ }
  }

  function start(event) {
    if (event.button !== 0 || !event.isPrimary || drag.current) return;
    const handle = event.currentTarget;
    const bounds = measure(handle);
    if (bounds.min >= bounds.max) return;
    event.preventDefault();
    handle.setPointerCapture(event.pointerId);
    drag.current = { id: event.pointerId, x: event.clientX, bounds };
    setResizing(true);
  }

  function move(event) {
    const active = drag.current;
    if (active?.id !== event.pointerId) return;
    active.ratio = ratioAt(active.bounds.width + event.clientX - active.x, active.bounds);
    setRatio(active.ratio);
  }

  function finish(event) {
    const active = drag.current;
    if (active?.id !== event.pointerId) return;
    drag.current = null;
    setResizing(false);
    if (active.ratio !== undefined) saveRatio(active.ratio);
  }

  function resizeWithKeyboard(event) {
    const { key } = event;
    if (!["ArrowLeft", "ArrowRight", "Home", "End", "Enter"].includes(key) || drag.current) return;
    event.preventDefault();
    if (key === "Enter") {
      saveRatio(null);
      return;
    }
    const bounds = measure(event.currentTarget);
    const width = key === "Home" ? bounds.min : key === "End" ? bounds.max
      : bounds.width + (key === "ArrowLeft" ? -24 : 24);
    saveRatio(ratioAt(width, bounds));
  }

  const classes = ["research-body", view === "answer" && "full-reader", view === "graph" && "full-graph",
    resizing && "resizing-research"].filter(Boolean).join(" ");
  const tracks = ratio === null ? undefined : {
    "--research-graph-track": `${ratio}fr`,
    "--research-answer-track": `${1 - ratio}fr`,
  };

  return <div className={classes} style={tracks}>
    {graph}
    {view === "split" && <div ref={divider} className="research-divider" role="separator" aria-orientation="vertical"
      aria-label={t("Độ rộng đồ thị nghiên cứu")}
      title={t("Kéo để đổi độ rộng. Nhấp đúp để khôi phục mặc định.")}
      tabIndex={0}
      onPointerDown={start} onPointerMove={move} onPointerUp={finish}
      onPointerCancel={finish} onLostPointerCapture={finish}
      onDoubleClick={() => saveRatio(null)} onKeyDown={resizeWithKeyboard}
    />}
    {children}
  </div>;
}
