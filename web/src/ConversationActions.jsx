import { useLocale } from "./locale";
import React, { useId, useRef } from "react";
import { Archive, ArchiveRestore, Ellipsis, FolderOpen, Pencil, Share2 } from "lucide-react";

export default function ConversationActions({ conversation, archivePending, onRename, onArchive, onOpenFolder, onShare }) {
  const { t } = useLocale();
  const id = useId();
  const panel = useRef(null);
  const archived = !!conversation.archived_at;
  const archiveBlocked = !archived && conversation.status === "recording";
  const label = t("Tùy chọn {title}", { title: conversation.title });
  const ArchiveIcon = archived ? ArchiveRestore : Archive;

  function run(action) {
    panel.current.hidePopover();
    action(conversation);
  }

  return <>
    <button type="button" className="conversation-actions-trigger" aria-label={label} title={label}
      popoverTarget={id}><Ellipsis size={17} aria-hidden="true" /></button>
    <div ref={panel} id={id} className="conversation-actions-popover" popover="auto" role="group" aria-label={label}
      onKeyDown={event => { if (event.key === "Escape") event.stopPropagation(); }}>
      <button type="button" onClick={() => run(onRename)}><Pencil size={15} />{t("Đổi tên")}</button>
      <button type="button" disabled={archivePending || archiveBlocked}
        title={archiveBlocked ? t("Tạm dừng thu transcript để lưu trữ") : undefined}
        onClick={() => run(onArchive)}><ArchiveIcon size={15} />{archived ? t("Khôi phục") : t("Lưu trữ")}</button>
      <button type="button" onClick={() => run(onOpenFolder)}><FolderOpen size={15} />{t("Mở thư mục")}</button>
      <button type="button" onClick={() => run(onShare)}><Share2 size={15} />{t("Chia sẻ qua mạng nội bộ")}</button>
    </div>
  </>;
}
