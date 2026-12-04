import { useLocale } from "./locale";
import React, { useState } from "react";

export default function OllamaSettings({ url, model, onChange, loadModels, disabled }) {
  const { t } = useLocale();
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState(null);
  const current = result?.url === url ? result : null;
  async function discover() {
    setLoading(true);
    setResult(null);
    try {
      setResult({ url, models: await loadModels(url) });
    } catch (error) {
      setResult({ url, error: error.message });
    } finally {
      setLoading(false);
    }
  }
  return <>
    <label className="field">
      <span>{t("Base URL Ollama LAN")}</span>
      <input type="url" value={url} maxLength={500} placeholder={t("http://192.168.x.x:11434/v1")}
        spellCheck={false} disabled={disabled} onChange={e => onChange("ollama_base_url", e.target.value)} />
    </label>
    <label className="field">
      <span>{t("Mô hình Ollama LAN")}</span>
      <div className="inline">
        <input aria-label={t("Mô hình Ollama LAN")} list="ollama-lan-models" value={model} maxLength={200}
          spellCheck={false} disabled={disabled} onChange={e => onChange("ollama_model", e.target.value)} />
        <datalist id="ollama-lan-models">
          {current?.models?.map(({ id }) => <option key={id} value={id} />)}
        </datalist>
        <button type="button" disabled={disabled || loading || !url.trim()} onClick={discover}>
          {loading ? t("Đang tải…") : t("Tải model")}
        </button>
      </div>
    </label>
    {current && <p role="status" className="muted">
      {current.error || (current.models.length ? t("Đã tải {length} model từ Ollama.", { length: current.models.length }) : t("Máy chủ chưa có model."))}
    </p>}
  </>;
}
