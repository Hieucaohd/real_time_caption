import { useLocale } from "./locale";
import React, { useState } from "react";
import { ExternalLink } from "lucide-react";

export default function OpenChatGPTAnswer({ response, chatgptAllowed, onOpen }) {
  const { t } = useLocale();
  const [opening, setOpening] = useState(false);
  const [error, setError] = useState("");
  const position = response.response_position;
  const hasLocation = !!response.response_conversation_url && Number.isInteger(position) && position > 0;
  const title = !chatgptAllowed ? t("Đăng nhập ChatGPT trên Chrome rồi kiểm tra lại trong Settings.")
    : hasLocation ? t("Mở tab mới và cuộn tới câu trả lời thứ {response_position}", { response_position: position })
      : t("Cập nhật link và số thứ tự câu trả lời trong mục Nguồn ChatGPT.");

  async function open() {
    setOpening(true);
    setError("");
    try { await onOpen(); }
    catch (e) { setError(e.message); }
    finally { setOpening(false); }
  }

  return <span className="inline">
    <button type="button" disabled={!chatgptAllowed || !hasLocation || opening} title={title} onClick={open}>
      <ExternalLink size={14} aria-hidden="true" />{opening ? t("Đang mở…") : t("Mở trên ChatGPT")}
    </button>
    {error && <small role="alert">{t(error)}</small>}
  </span>;
}
