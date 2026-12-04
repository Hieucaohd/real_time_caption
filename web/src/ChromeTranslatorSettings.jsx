import { useLocale } from "./locale";
import React, { useEffect, useState } from "react";
import { chromeTranslator } from "./chromeTranslator";

const errors = {
  unsupported: "Trình duyệt này chưa hỗ trợ Translator API. Hãy mở app bằng Chrome desktop qua launch_chrome.bat.",
  languages: "Hãy chọn hai ngôn ngữ nguồn và đích khác nhau.",
  unavailable: "Chrome chưa hỗ trợ cặp ngôn ngữ này trên thiết bị.",
  prepare: "Chưa khởi tạo được mô hình. Kiểm tra kết nối tải gói ngôn ngữ và dung lượng máy, rồi thử lại.",
};

export default function ChromeTranslatorSettings({ source, target }) {
  const { t } = useLocale();
  const [, render] = useState(0);
  const [availability, setAvailability] = useState({});
  const pair = `${source}:${target}`;
  useEffect(() => chromeTranslator.subscribe(() => render((n) => n + 1)), []);
  useEffect(() => {
    let active = true;
    chromeTranslator.availability(source, target).then(
      (value) => active && setAvailability({ pair, value }),
      (error) => active && setAvailability({ pair, error: error.code || "prepare" }),
    );
    return () => { active = false; };
  }, [source, target, pair]);
  const state = chromeTranslator.state(source, target);
  const current = availability.pair === pair ? availability : {};
  const error = current.error || (current.value === "unavailable" ? "unavailable" : "") || state.code;
  const busy = state.status === "preparing";
  return <section className="card" aria-label="Chrome Translator API">
    <p>{t("Dịch ngay trên máy, không cần API key và không tính phí theo ký tự. Giữ tab ứng dụng mở trong Chrome được chạy bằng launch_chrome.bat.")}</p>
    <p>{t("Lần đầu dùng một cặp ngôn ngữ có thể cần tải gói qua Internet.")}</p>
    <button type="button" disabled={busy || !!current.error || current.value === "unavailable" || state.status === "ready"}
      onClick={() => chromeTranslator.prepare(source, target).catch(() => {})}>
      {busy ? t("Đang khởi tạo…") : state.status === "ready" ? t("Đã sẵn sàng") : t("Tải / khởi tạo gói ngôn ngữ")}
    </button>
    <p role="status">{state.status === "ready" ? t("Sẵn sàng dịch {source} → {target}.", { source: source, target: target })
      : busy ? t("Đang chuẩn bị {source} → {target}: {progress}%", { source: source, target: target, progress: state.progress })
      : current.value === "available" ? t("Gói ngôn ngữ đã có trên máy; có thể khởi tạo ngay.")
      : t("Sau khi khởi tạo, bấm Lưu cài đặt và bật Auto translate để dịch tự động.")}</p>
    {busy && <progress max="100" value={state.progress} aria-label={t("Tiến trình tải gói ngôn ngữ")} />}
    {error && <p role="alert" className="alert">{errors[error] || errors.prepare}</p>}
    <small>{t("Để cập nhật nhanh: đặt Số câu mỗi nhóm = 1; bật Dịch ngay khi đang nói để dịch trước khi hết câu. Bản dịch tạm có thể thay đổi khi có thêm từ.")}</small>
  </section>;
}
