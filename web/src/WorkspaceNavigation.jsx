import React, { useEffect, useId, useRef } from "react";
import { ChevronDown, Settings2, X } from "lucide-react";
import { useLocale } from "./locale";
import usePeekPanel from "./usePeekPanel";

export default function WorkspaceNavigation({ title, tabs, tab, tabLocked, selectTab, settingsTab, setSettingsTab, closeNotifications, settings, settingsSlotRef }) {
  const { t } = useLocale();
  const menu = usePeekPanel(true);
  const settingsPanel = useRef(null);
  const menuId = useId(), settingsId = useId();
  const activeLabel = t(tabs.find(([key]) => key === tab)[2]);
  const settingsTitle = settingsTab && t("Cài đặt {label}", { label: t(tabs.find(([key]) => key === settingsTab)[2]) });
  const menuOpen = menu.open && !settingsTab;

  function openSettings(key) {
    menu.close();
    closeNotifications();
    setSettingsTab(key);
  }

  useEffect(() => {
    if (!settingsTab) return;
    settingsPanel.current?.focus();
    function dismiss(event) {
      if (!menu.root.current?.contains(event.target) && !event.target.closest(".modal-backdrop")) setSettingsTab(null);
    }
    function escape(event) {
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector(".modal-backdrop")) {
        setSettingsTab(null);
        menu.trigger.current?.focus();
      }
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [settingsTab, setSettingsTab]);

  return <div className="workspace-navigation" ref={menu.root} {...(!settingsTab && menu.events)}>
    <h1 aria-label={title}>
      <button type="button" className="workspace-tab-trigger" data-workspace-menu ref={menu.trigger}
        title={title} aria-expanded={menuOpen} aria-controls={menuId} onClick={() => {
          closeNotifications();
          setSettingsTab(null);
          menu.togglePin();
        }}>
        <span className="workspace-conversation-name">{title}</span>
        <span className="workspace-current-tab">{activeLabel}</span>
        <ChevronDown size={16} aria-hidden="true" />
      </button>
    </h1>
    <nav id={menuId} ref={menu.panel} className="workspace-tab-menu" aria-label={t("Tab cuộc hội thoại")} hidden={!menuOpen}>
      {tabs.map(([key, Icon, label]) => <div className="workspace-tab-row" key={key}>
        <button type="button" data-workspace-tab={key} className="workspace-tab-choice" aria-current={key === tab ? "page" : undefined}
          disabled={tabLocked(key)} onClick={() => {
            selectTab(key);
            menu.close();
            menu.trigger.current?.focus();
          }}>
          <Icon size={17} aria-hidden="true" />{t(label)}
        </button>
        <button type="button" data-tab-settings={key} className="workspace-tab-settings" aria-controls={settingsId}
          aria-haspopup="dialog" aria-label={t("Cài đặt {label}", { label: t(label) })}
          title={t("Cài đặt {label}", { label: t(label) })} onClick={() => openSettings(key)}>
          <Settings2 size={17} aria-hidden="true" />
        </button>
      </div>)}
    </nav>
    {settingsTab && <section className="job-notification-panel tab-settings-panel" key={settingsTab} id={settingsId} ref={settingsPanel}
      data-workspace-settings={settingsTab}
      aria-label={settingsTitle} role="dialog" tabIndex={-1}>
      <div className="job-notification-heading">
        <h2>{settingsTitle}</h2>
        <button type="button" aria-label={t("Đóng {value1}", { value1: settingsTitle.toLowerCase() })} onClick={() => {
          setSettingsTab(null);
          menu.trigger.current?.focus();
        }}><X size={16} aria-hidden="true" /></button>
      </div>
      <div className="tab-settings-body">
        {settings}
        <div ref={settingsSlotRef} className="tab-settings-slot" />
      </div>
    </section>}
  </div>;
}
