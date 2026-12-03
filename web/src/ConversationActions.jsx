import React, { useId, useRef } from "react";
import { Archive, ArchiveRestore, Ellipsis, FolderOpen, Pencil } from "lucide-react";

export default function ConversationActions({ conversation, archivePending, onRename, onArchive, onOpenFolder }) {
  const id = useId();
  const panel = useRef(null);
  const archived = !!conversation.archived_at;
  const archiveBlocked = !archived && conversation.status === "recording";
  const label = `Tùy chọn ${conversation.title}`;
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
      <button type="button" onClick={() => run(onRename)}><Pencil size={15} />Đổi tên</button>
      <button type="button" disabled={archivePending || archiveBlocked}
        title={archiveBlocked ? "Tạm dừng thu transcript để lưu trữ" : undefined}
        onClick={() => run(onArchive)}><ArchiveIcon size={15} />{archived ? "Khôi phục" : "Lưu trữ"}</button>
      <button type="button" onClick={() => run(onOpenFolder)}><FolderOpen size={15} />Mở thư mục</button>
    </div>
  </>;
}
