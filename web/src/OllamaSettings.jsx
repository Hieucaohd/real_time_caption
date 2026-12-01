import React, { useState } from "react";

export default function OllamaSettings({ url, model, onChange, loadModels, disabled }) {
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
      <span>Base URL Ollama LAN</span>
      <input type="url" value={url} maxLength={500} placeholder="http://192.168.x.x:11434/v1"
        spellCheck={false} disabled={disabled} onChange={e => onChange("ollama_base_url", e.target.value)} />
    </label>
    <label className="field">
      <span>Mô hình Ollama LAN</span>
      <div className="inline">
        <input aria-label="Mô hình Ollama LAN" list="ollama-lan-models" value={model} maxLength={200}
          spellCheck={false} disabled={disabled} onChange={e => onChange("ollama_model", e.target.value)} />
        <datalist id="ollama-lan-models">
          {current?.models?.map(({ id }) => <option key={id} value={id} />)}
        </datalist>
        <button type="button" disabled={disabled || loading || !url.trim()} onClick={discover}>
          {loading ? "Đang tải…" : "Tải model"}
        </button>
      </div>
    </label>
    {current && <p role="status" className="muted">
      {current.error || (current.models.length ? `Đã tải ${current.models.length} model từ Ollama.` : "Máy chủ chưa có model.")}
    </p>}
  </>;
}
