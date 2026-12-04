import { useLocale } from "./locale";
import React, { useLayoutEffect, useMemo, useRef, useState } from "react";

export default function TranslationReading({ cid, lines, reading, capture, showRealtime, follow, source, target }) {
  const { t } = useLocale();
  const scroll = useRef(null);
  const [hovered, setHovered] = useState(null);
  const segments = reading?.segments || [];
  const memberIds = (segment) => segment.line_ids || [segment.line_id];
  const sourceGroups = useMemo(() => {
    const groups = new Map();
    for (const segment of segments) {
      const ids = memberIds(segment);
      for (const id of ids) groups.set(id, groups.has(id) ? [...new Set([...groups.get(id), ...ids])] : ids);
    }
    return groups;
  }, [segments]);
  const highlighted = hovered?.cid === cid ? hovered.ids.filter((id) => sourceGroups.has(id)) : [];
  const highlightedIds = new Set(highlighted);
  const groupHighlights = new Map();
  const isHighlighted = (ids) => {
    // Hundreds of source spans may share one translated paragraph. Compute
    // the intersection once per group, rather than scanning it for every span.
    if (!groupHighlights.has(ids))
      groupHighlights.set(ids, ids.some((id) => highlightedIds.has(id)));
    return groupHighlights.get(ids);
  };
  const sentenceProps = (ids) => ids.length ? ({
    className: `translation-sentence${isHighlighted(ids) ? " is-highlighted" : ""}`,
    tabIndex: 0,
    onMouseEnter: () => setHovered({ cid, ids }),
    onMouseLeave: () => setHovered(null),
    onFocus: () => setHovered({ cid, ids }),
    onBlur: () => setHovered(null),
  }) : { className: "translation-sentence" };
  const original = lines.map((line) => line.source_text).join(" ");
  const translated = (reading?.segments || []).map((segment) => segment.text).join(" ");
  const realtime = reading?.realtime || [];
  const liveTranslation = realtime.map((segment) => segment.text).join(" ");
  const liveSource = capture?.active && capture.conversation_id === cid ? capture.partial : "";
  useLayoutEffect(() => {
    if (!follow) return;
    const panel = scroll.current;
    if (panel) panel.scrollTop = panel.scrollHeight;
  }, [cid, original, translated, liveSource, liveTranslation, showRealtime, follow]);
  return (
    <div className={`translation-reading${showRealtime ? " with-realtime" : ""}`} aria-label={t("Đọc song song")}>
      <div className="translation-reading-head">
        <header><h3>{t("Nguyên văn")}{" "}<small>{source}</small></h3><span>{lines.length}{" "}{t("câu")}</span></header>
        {showRealtime && <header><h3>{t("Dịch realtime")}{" "}<small>{target}</small></h3><span>{realtime.length}{" "}{t("đoạn")}</span></header>}
        <header><h3>{reading?.paragraph_sync ? t("Bản dịch đồng bộ") : t("Dịch đã chốt")} <small>{target}</small></h3><span>{reading?.translated_lines || 0}/{lines.length}{" "}{t("câu")}</span></header>
      </div>
      <div className="translation-reading-scroll scroll" ref={scroll} tabIndex={0} aria-label={t("Cuộn nguyên văn và bản dịch")}>
        <div className="translation-reading-columns">
        <section className="translation-reading-text" aria-label={t("Đoạn nguyên văn")}>
          <p lang={source}>{lines.map((line, index) => <React.Fragment key={line.id}>
            {index > 0 && " "}<span data-line-id={line.id} {...sentenceProps(sourceGroups.get(line.id) || [])}>{line.source_text}</span>
          </React.Fragment>)}{liveSource && <> <span className="translation-draft" title={t("Câu chưa kết thúc")}>{liveSource}</span></>}</p>
          {!original && !liveSource && <p className="muted">{t("Nội dung sẽ xuất hiện khi có transcript.")}</p>}
        </section>
        {showRealtime && <section className="translation-reading-text" aria-label={t("Đoạn dịch realtime")}>
          <p lang={target}>{realtime.map((segment, index) => <React.Fragment key={segment.id}>
            {index > 0 && " "}<span data-realtime-id={segment.id}>{segment.text}</span>
          </React.Fragment>)}</p>
          {!liveTranslation && <p className="muted">{t("Bật Auto translate để dịch ngay khi đang nói. Nội dung realtime được lưu riêng, không bị bản dịch đã chốt thay thế.")}</p>}
        </section>}
        <section className="translation-reading-text" aria-label={t("Đoạn bản dịch")}>
          <p lang={target}>{segments.map((segment, index) => <React.Fragment key={segment.line_id}>
            {index > 0 && " "}<span data-line-id={segment.line_id} {...sentenceProps(memberIds(segment))}>{segment.text}</span>
          </React.Fragment>)}</p>
          {!translated && <p className="muted">{t("Bản dịch được thêm vào đây khi câu đã chốt và dịch xong. Bật Auto translate để dịch liên tục.")}</p>}
        </section>
        </div>
      </div>
    </div>
  );
}
