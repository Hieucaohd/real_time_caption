import { useEffect, useId, useRef, useState } from "react";
import { Copy, Share2, X } from "lucide-react";
import { useLocale } from "./locale";
import "./conversation-share.css";

export default function ConversationShare({ conversation, api, close }) {
  const { t, language } = useLocale();
  const heading = useId();
  const dismiss = useRef(null);
  const base = `/conversations/${conversation.id}/lan-share`;
  const [mode, setMode] = useState("readonly");
  const path = `${base}?mode=${mode}`;
  const [data, setData] = useState(null);
  const [host, setHost] = useState("");
  const [pending, setPending] = useState("");
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [devices, setDevices] = useState([]);
  const share = data?.share;

  useEffect(() => {
    const previous = document.activeElement;
    dismiss.current?.focus();
    return () => previous?.focus();
  }, []);

  useEffect(() => {
    let active = true;
    const controller = new AbortController();
    api(path, { signal: controller.signal }).then(value => {
      if (active) {
        setData(value);
        setHost(value.share?.host || value.addresses[0] || "");
      }
    }).catch(err => { if (active) setError(err.message); });
    return () => { active = false; controller.abort(); };
  }, [api, path]);

  useEffect(() => {
    if (mode !== "interactive" || !share) return;
    const controller = new AbortController();
    let timer;
    async function poll() {
      try {
        const list = await api(`${base}/devices`, { signal: controller.signal });
        if (!controller.signal.aborted) setDevices(list);
      } catch (err) {
        if (!controller.signal.aborted) setError(err.message);
      }
      if (!controller.signal.aborted) timer = setTimeout(poll, 1600);
    }
    poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [api, base, mode, share]);

  function selectMode(value) {
    setMode(value);
    setData(null);
    setHost("");
    setDevices([]);
    setError("");
    setNotice("");
  }

  async function changeApproval(device, approved) {
    setPending(device);
    setError("");
    try {
      setDevices(await api(`${base}/devices/${device}`, { method: "PUT", body: { approved } }));
    } catch (err) {
      setError(err.message);
    } finally {
      setPending("");
    }
  }

  async function change(method) {
    setPending(method);
    setError("");
    setNotice("");
    try {
      if (method === "POST") setData(await api(path, { method, body: { host } }));
      else {
        await api(path, { method }, true);
        setData(current => ({ ...current, share: null, inactive: false }));
        setNotice("Đã dừng chia sẻ.");
      }
    } catch (err) {
      setError(err.message);
    } finally {
      setPending("");
    }
  }

  async function copyLink() {
    try {
      await navigator.clipboard.writeText(data.share.url);
      setNotice("Đã sao chép liên kết.");
    } catch {
      setError("Không copy được");
    }
  }

  return <div className="modal-backdrop">
    <section className="modal conversation-share" role="dialog" aria-modal="true" aria-labelledby={heading}
      onKeyDown={event => { if (event.key === "Escape" && !pending) { event.stopPropagation(); close(); } }}>
      <div className="modal-head">
        <h2 id={heading}>{t("Chia sẻ qua mạng nội bộ")}</h2>
        <button type="button" ref={dismiss} aria-label={t("Đóng cửa sổ chia sẻ")} disabled={!!pending} onClick={close}><X size={18} /></button>
      </div>
      <div className="modal-body">
        <strong>{conversation.title}</strong>
        <label className="field"><span>{t("Chế độ chia sẻ")}</span>
          <select value={mode} disabled={!!pending} onChange={event => selectMode(event.target.value)}>
            <option value="readonly">{t("Chỉ đọc")}</option>
            <option value="interactive">{t("Chia sẻ tương tác")}</option>
          </select>
        </label>
        <p>{t(mode === "interactive"
          ? "Thiết bị khách cần được duyệt trước khi gửi tác vụ tới máy chủ."
          : "Thiết bị cùng mạng có liên kết có thể xem cuộc hội thoại ở chế độ chỉ đọc khi backend đang chạy.")}</p>
        {!data && !error && <p role="status">{t("Đang tìm địa chỉ mạng nội bộ…")}</p>}
        {data && !share && <>
          {data.inactive && <p>{t("Địa chỉ LAN của liên kết cũ hiện không khả dụng. Tạo liên kết mới để tiếp tục chia sẻ.")}</p>}
          {data.addresses.length ? <label className="field">
            <span>{t("Địa chỉ mạng nội bộ")}</span>
            <select value={host} onChange={event => setHost(event.target.value)} disabled={!!pending}>
              {data.addresses.map(address => <option key={address}>{address}</option>)}
            </select>
          </label> : <p>{t("Chưa tìm thấy địa chỉ IPv4 nội bộ. Kết nối Wi-Fi hoặc Ethernet rồi mở lại cửa sổ này.")}</p>}
        </>}
        {share && <>
          <img className="conversation-share-qr" src={share.qr} alt={t("Mã QR của liên kết chia sẻ")} width="180" height="180" />
          <label className="field"><span>{t(mode === "interactive" ? "Liên kết tương tác" : "Liên kết chỉ đọc")}</span>
            <input value={share.url} readOnly onFocus={event => event.target.select()} />
          </label>
          <small>{t("Hết hạn lúc {time}", { time: new Date(share.expires_at * 1000).toLocaleString(language) })}</small>
        </>}
        {mode === "interactive" && share && <section className="share-device-approval">
          <h3>{t("Thiết bị khách")}</h3>
          <p>{t("Đối chiếu mã hiển thị trên thiết bị khách trước khi duyệt.")}</p>
          {devices.filter(device => device.status !== "revoked").length === 0 && <small>{t("Chưa có yêu cầu từ thiết bị nào.")}</small>}
          <ul>{devices.filter(device => device.status !== "revoked").map(device => <li key={device.id}>
            <span><strong>{device.name}</strong> · <code>{device.code}</code><small>{t(device.status === "approved" ? "Đã duyệt" : "Chờ duyệt")}</small></span>
            <div>
              {device.status === "pending" && <button type="button" className="primary" disabled={!!pending}
                aria-label={t("Duyệt {name}", { name: device.name })} onClick={() => changeApproval(device.id, true)}>{t("Duyệt")}</button>}
              <button type="button" disabled={!!pending} onClick={() => changeApproval(device.id, false)}>
                {t(device.status === "pending" ? "Từ chối" : "Thu hồi quyền")}
              </button>
            </div>
          </li>)}</ul>
        </section>}
        {notice && <p role="status">{t(notice)}</p>}
        {error && <p className="alert" role="alert">{t(error)}</p>}
      </div>
      <div className="modal-foot">
        {(share || data?.inactive) && <button type="button" disabled={!!pending} onClick={() => change("DELETE")}>
          {pending === "DELETE" ? "…" : t("Dừng chia sẻ")}
        </button>}
        {share ? <button type="button" className="primary" disabled={!!pending} onClick={copyLink}>
          <Copy size={16} />{t("Sao chép liên kết")}
        </button> : <button type="button" className="primary" disabled={!host || !!pending} onClick={() => change("POST")}>
          <Share2 size={16} />{pending === "POST" ? "…" : t("Tạo liên kết 24 giờ")}
        </button>}
      </div>
    </section>
  </div>;
}
