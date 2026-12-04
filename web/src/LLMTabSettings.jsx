import { useLocale } from "./locale";
import React, { useState } from "react";
import { ChevronDown, Save, Settings2 } from "lucide-react";
import { LLMProviderField } from "./ChatGPTProfile";
import { apiProviderInfo } from "./llmProviders";

export default function LLMTabSettings({ tab, tabs, settings, preferences, save, openSettings, locked = false }) {
  const { t } = useLocale();
  const [selectedTab, setSelectedTab] = useState(tabs[0][0]);
  const scope = tab || selectedTab;
  const saved = preferences.llm_tab_overrides?.[scope] || { provider: "", model: "" };
  const [draft, setDraft] = useState(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const value = draft || saved;
  const provider = apiProviderInfo(value.provider);
  const models = settings.api_model_choices?.[value.provider];
  const defaultModel = settings[`${value.provider}_model`];
  const effective = preferences.llm_tab_targets?.[scope];
  const readOnly = locked || saving;
  const disabled = readOnly || (value.provider === saved.provider && value.model === saved.model);

  async function submit(event) {
    event.preventDefault();
    if (disabled) return;
    setSaving(true);
    setError("");
    try {
      await save(scope, value);
      setDraft(null);
    } catch (err) {
      setError(err.message);
    } finally {
      setSaving(false);
    }
  }

  return <details className="llm-tab-settings">
    <summary><Settings2 size={14} /><strong>{t("Cài đặt nâng cao")}</strong><ChevronDown className="settings-chevron" size={15} /></summary>
    <form className="llm-tab-form" onSubmit={submit}>
      <p className="muted">{t("Cấu hình AI này áp dụng cho tab trong cuộc hội thoại hiện tại.")}</p>
      <div className="form-grid">
        {!tab && <label className="field"><span>{t("Tab hỏi đáp")}</span>
          <select value={selectedTab} disabled={saving} onChange={event => {
            setSelectedTab(event.target.value);
            setDraft(null);
            setError("");
          }}>
            {tabs.map(([key, , label]) => <option key={key} value={key}>{t(label)}</option>)}
          </select>
        </label>}
        <LLMProviderField provider={value.provider} setProvider={provider => setDraft({ provider, model: "" })}
          disabled={readOnly} inherit />
        {provider && <label className="field"><span>{t("Mô hình")}{" "}{provider.label}</span>
          {models ? <select value={value.model} disabled={readOnly}
            onChange={event => setDraft({ ...value, model: event.target.value })}>
            <option value="">{t("Dùng model trong Settings (")}{defaultModel}{t(")")}</option>
            {Object.entries(models).map(([id, name]) => <option key={id} value={id}>{name}</option>)}
          </select> : <input value={value.model} maxLength={200} spellCheck={false} disabled={readOnly}
            placeholder={defaultModel} onChange={event => setDraft({ ...value, model: event.target.value })} />}
        </label>}
      </div>
      <div className="inline">
        <button type="submit" disabled={disabled}><Save size={15} />{saving ? t("Đang lưu…") : t("Lưu cấu hình AI")}</button>
        {effective && <small className="muted">{t("Đang dùng")}{" "}{apiProviderInfo(effective.provider)?.label || "ChatGPT"}{effective.model && ` · ${effective.model}`}</small>}
      </div>
      {provider && <p className="muted">{t("Thông tin kết nối dùng từ")}{" "}<button type="button" onClick={openSettings}>{t("Settings chung")}</button>.
        {!models && t(" Để trống model để dùng model trong Settings.")}</p>}
      {locked && <p className="muted">{t("Bấm Stop và chờ Chat realtime dừng để đổi cấu hình AI.")}</p>}
      {error && <p role="alert">{t(error)}</p>}
    </form>
  </details>;
}
