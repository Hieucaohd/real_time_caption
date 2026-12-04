import { useLocale } from "./locale";
import React, { useEffect, useRef, useState } from "react";
import { apiProviderInfo } from "./llmProviders";
import OllamaSettings from "./OllamaSettings";

const plans = [
  ["free", "Free"], ["go", "Go"], ["plus", "Plus"], ["pro", "Pro"],
  ["business", "Business"], ["enterprise", "Enterprise"], ["edu", "Edu"], ["other", "Khác"],
];

export function SignedOutNotice({ openSettings }) {
  const { t } = useLocale();
  return <p className="chatgpt-free-notice">{t("Các thao tác ChatGPT đang tắt. Sau khi đăng nhập, bấm “Kiểm tra trên Chrome” trong")}{" "}
    {openSettings ? <button type="button" onClick={openSettings}>{t("Mở cài đặt ChatGPT")}</button> : t("Settings ở cửa sổ chính")}.
  </p>;
}

export function FreeAttachmentNotice({ setup = false }) {
  const { t } = useLocale();
  return <p className="chatgpt-free-notice">
    {setup
      ? t("Với gói Free, app tắt đính kèm file, dán ảnh và chụp màn hình. Bạn vẫn có thể chat bằng văn bản theo hạn mức của ChatGPT.")
      : t("App đã tắt đính kèm file, dán ảnh và chụp màn hình cho gói Free. Bạn có thể đổi gói trong Settings.")}
  </p>;
}

export function loginStatusLabel(status) {
  return { signed_in: "Đã đăng nhập", signed_out: "Chưa đăng nhập", unknown: "Chưa xác nhận được đăng nhập" }[status] || "Chưa kiểm tra";
}

export function ChatGPTPlanField({ plan, setPlan, disabled }) {
  const { t } = useLocale();
  return <label className="field">
    <span>{t("Gói ChatGPT")}</span>
    <select value={plan} onChange={e => setPlan(e.target.value)} required disabled={disabled}>
      <option value="" disabled>{t("Chọn gói…")}</option>
      {plans.map(([key, label]) => <option key={key} value={key}>{t(label)}</option>)}
    </select>
  </label>;
}

export function LLMProviderField({ provider, setProvider, disabled, inherit }) {
  const { t } = useLocale();
  return <label className="field">
    <span>{t("Cách gửi câu hỏi")}</span>
    <select aria-label={t("Cách gửi câu hỏi")} value={provider} onChange={e => setProvider(e.target.value)} disabled={disabled}>
      {inherit && <option value="">{t("Dùng Settings chung")}</option>}
      <option value="chatgpt">{t("Tab ChatGPT trên Chrome")}</option>
      <option value="openrouter">{t("OpenRouter API")}</option>
      <option value="cloudflare">Cloudflare Workers AI</option>
      <option value="groq">Groq Cloud</option>
      <option value="ollama">Ollama LAN</option>
    </select>
  </label>;
}

export function LLMModelField({ provider, options, model, setModel, disabled }) {
  const { t } = useLocale();
  if (!options) return null;
  return <label className="field">
    <span>{t("Mô hình")}{" "}{apiProviderInfo(provider)?.label}</span>
    <select value={model || ""} onChange={e => setModel(e.target.value)} disabled={disabled} title={model}>
      {!Object.hasOwn(options, model) && <option value={model || ""} disabled>{model || t("Chọn mô hình…")}</option>}
      {Object.entries(options).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
    </select>
  </label>;
}

export default function LLMSetupDialog({ settings, setupChatGPT, setupApiProvider, loadOllamaModels }) {
  const { t } = useLocale();
  const dialog = useRef(null);
  const [provider, setProvider] = useState(settings.llm_provider || "chatgpt");
  const [plan, setPlan] = useState(settings.chatgpt_plan || "");
  const [apiKey, setApiKey] = useState("");
  const [accountId, setAccountId] = useState(settings.cloudflare_account_id || "");
  const [ollama, setOllama] = useState({
    ollama_base_url: settings.ollama_base_url || "", ollama_model: settings.ollama_model || "",
  });
  const [selectedModels, setSelectedModels] = useState({});
  const [saving, setSaving] = useState(false), [error, setError] = useState("");
  const apiProvider = apiProviderInfo(provider);
  const modelOptions = settings.api_model_choices?.[provider];
  const model = selectedModels[provider] ?? settings[`${provider}_model`];
  const cloudflare = provider === "cloudflare";
  const hasKey = !!settings[`${provider}_key_saved`];
  const local = provider === "ollama";
  const credentialsSaved = local ? !!(settings.ollama_base_url && settings.ollama_model)
    : hasKey && (!cloudflare || !!settings.cloudflare_account_id);
  const canSave = local ? !!(ollama.ollama_base_url.trim() && ollama.ollama_model.trim())
    : apiProvider ? (hasKey || !!apiKey.trim()) && (!cloudflare || !!accountId.trim()) : !!plan;
  useEffect(() => {
    const element = dialog.current;
    element.showModal();
    return () => element.close();
  }, []);
  async function finish(skip = false) {
    if (saving || (!canSave && !skip)) return;
    setSaving(true);
    setError("");
    try {
      if (apiProvider) {
        const values = { llm_provider: provider };
        if (modelOptions && Object.hasOwn(modelOptions, model)) values[`${provider}_model`] = model;
        if (!skip) {
          if (local) Object.assign(values, ollama);
          else {
            if (apiKey.trim()) values[`${provider}_api_key`] = apiKey.trim();
            if (cloudflare) values.cloudflare_account_id = accountId.trim();
          }
        }
        await setupApiProvider(values);
      }
      else await setupChatGPT(plan);
    }
    catch (err) { setError(err.message); }
    finally { setSaving(false); }
  }
  return <dialog ref={dialog} className="modal chatgpt-profile-dialog" aria-labelledby="chatgpt-profile-title" onCancel={e => e.preventDefault()}>
    <form onSubmit={e => { e.preventDefault(); finish(); }}>
      <div className="modal-head"><h2 id="chatgpt-profile-title">{t("Thiết lập hỏi đáp")}</h2></div>
      <div className="modal-body">
        <LLMProviderField provider={provider} setProvider={(value) => { setProvider(value); setApiKey(""); setError(""); }} disabled={saving} />
        {apiProvider ? <>
          <LLMModelField provider={provider} options={modelOptions} model={model} disabled={saving}
            setModel={value => setSelectedModels(old => ({ ...old, [provider]: value }))} />
          {cloudflare && <label className="field">
            <span>{t("Cloudflare Account ID")}</span>
            <input autoComplete="off" spellCheck={false} required maxLength={32}
              value={accountId} disabled={saving} onChange={e => setAccountId(e.target.value)} />
          </label>}
          {local ? <OllamaSettings url={ollama.ollama_base_url} model={ollama.ollama_model} disabled={saving}
            onChange={(key, value) => setOllama(old => ({ ...old, [key]: value }))} loadModels={loadOllamaModels} />
            : <label className="field">
            <span>{t(apiProvider.keyLabel)}</span>
            <input type="password" autoComplete="new-password" required={!hasKey} maxLength={512}
              value={apiKey} disabled={saving} onChange={e => setApiKey(e.target.value)}
              placeholder={hasKey ? t("Đã lưu khóa · nhập để thay") : t("Nhập API key")} />
          </label>}
          {!credentialsSaved && <p className="muted">{t("Bạn vẫn có thể dùng Transcript và Translation. Các tab hỏi đáp sẽ mở khi bạn lưu")}{" "}{t(apiProvider.credentials)}.</p>}
        </> : <>
          <ChatGPTPlanField plan={plan} setPlan={setPlan} disabled={saving} />
          <p className="muted">{t("App kiểm tra trạng thái đăng nhập ChatGPT trên Chrome khi bạn bấm lưu.")}</p>
          {plan === "free" && <FreeAttachmentNotice setup />}
        </>}
        {error && <p role="alert">{t(error)}</p>}
      </div>
      <div className="modal-foot">
        <span role="status">{saving ? (apiProvider ? t("Đang lưu cài đặt…") : t("Đang kiểm tra đăng nhập trên Chrome…")) : ""}</span>
        {apiProvider && !credentialsSaved && <button type="button" onClick={() => finish(true)} disabled={saving}>
          {cloudflare || local ? t("Thiết lập sau") : t("Tiếp tục chưa có khóa")}
        </button>}
        <button type="submit" className="primary" disabled={saving || !canSave}>
          {t("Lưu và tiếp tục")}
        </button>
      </div>
    </form>
  </dialog>;
}
