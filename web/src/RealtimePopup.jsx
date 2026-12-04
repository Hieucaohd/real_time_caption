import { useLocale } from "./locale";
import React, { useEffect, useId, useRef, useState } from "react";
import { SlidersHorizontal, X } from "lucide-react";
import RealtimeChat from "./RealtimeChat";

export default function RealtimePopup({ cid, api, post }) {
  const { setLanguage, t } = useLocale();
  const [meta, setMeta] = useState(null), [opacity, setOpacity] = useState(null), [error, setError] = useState('');
  const [fontSize, setFontSize] = useState(null);
  const displayId = useId();
  const savedFont = useRef(null);
  const saved = useRef(null), writes = useRef(Promise.resolve());
  const base = `/conversations/${cid}/realtime-popup`;
  useEffect(() => {
    let alive = true;
    api(base).then(value => {
      if (!alive) return;
      setMeta(value); saved.current = value.opacity; setOpacity(value.opacity);
      savedFont.current = value.font_size ?? 16; setFontSize(savedFont.current);
      if (value.language) setLanguage(value.language);
      document.documentElement.dataset.theme = value.theme === 'dark' ? 'dark' : 'light';
    }).catch(e => { if (alive) setError(e.message); });
    return () => { alive = false; };
  }, [cid, api, setLanguage]);
  useEffect(() => {
    document.title = meta ? t("Chat realtime") + " · " + meta.title : t("Chat realtime");
  }, [meta, t]);
  useEffect(() => {
    if (opacity === null || opacity === saved.current) return;
    const timer = setTimeout(() => {
      // Serialize slider writes so a slower old request cannot overwrite the last drag.
      writes.current = writes.current.then(async () => {
        try {
          await api(base, { method: 'PUT', body: { opacity } });
          saved.current = opacity; setError('');
        } catch (e) { setError(e.message); }
      });
    }, 200);
    return () => clearTimeout(timer);
  }, [opacity, api, base]);
  useEffect(() => {
    if (fontSize === null || fontSize === savedFont.current) return;
    const timer = setTimeout(() => {
      writes.current = writes.current.then(async () => {
        try {
          await api(base + '/font-size', { method: 'PUT', body: { font_size: fontSize } });
          savedFont.current = fontSize; setError('');
        } catch (e) { setError(e.message); }
      });
    }, 200);
    return () => clearTimeout(timer);
  }, [fontSize, api, base]);
  function renderPopupControls(scrollOptions) {
    const displayLabel = t("Hiển thị cửa sổ nổi");
    return <>
      <button type="button" className="rt-action-control" aria-label={displayLabel} title={displayLabel}
        popoverTarget={displayId}><SlidersHorizontal size={17} aria-hidden="true" /></button>
      <section id={displayId} className="rt-status-panel rt-popup-display scroll" popover="auto" aria-label={displayLabel}>
        <h3 title={meta?.title}>{meta?.title || displayLabel}</h3>
        <label className="rt-popup-slider rt-font-size"><span>{t("Cỡ chữ")}</span>
          <input aria-label={t("Cỡ chữ popup")} type="range" min="1" max="32" step="1"
            disabled={!meta} value={fontSize ?? 16} onChange={e => setFontSize(Number(e.target.value))} />
          <span>{fontSize ?? 16}{t("px")}</span>
        </label>
        <label className="rt-popup-slider rt-opacity"><span>{t("Độ trong suốt")}</span>
          <input aria-label={t("Độ trong suốt popup")} type="range" min="0" max="60" step="5"
            disabled={!meta?.visible} value={100 - (opacity ?? 100)} onChange={e => setOpacity(100 - Number(e.target.value))} />
          <span>{100 - (opacity ?? 100)}%</span>
        </label>
        {scrollOptions}
      </section>
      <button type="button" className="rt-action-control" title={t("Đóng popup (tiếp tục phiên chat)")}
        aria-label={t("Đóng popup Chat realtime")}
        onClick={() => api(base, { method: 'DELETE' }).catch(e => setError(e.message))}><X size={17} aria-hidden="true" /></button>
    </>;
  }
  return <main className="realtime-popup compact-workspace focus-reading" style={{ '--rt-popup-font-size': `${fontSize ?? 16}px` }}>
    {error && <p className="rt-error" role="alert">{t(error)}</p>}
    {meta && !meta.visible && <p className="rt-notice">{t("Mở lại popup bằng nút Popup Chat realtime ở cửa sổ chính để kết nối điều khiển độ trong suốt.")}</p>}
    <RealtimeChat key={cid} cid={cid} api={api} post={post} popup readingFocus renderPopupControls={renderPopupControls} />
  </main>;
}
