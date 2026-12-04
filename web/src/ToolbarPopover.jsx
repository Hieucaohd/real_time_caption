import { useLocale } from "./locale";
import React, { useEffect, useId, useRef } from "react";
import { X } from "lucide-react";

export default function ToolbarPopover({ name, label, activePanel, setActivePanel, title, icon, children, wide }) {
  const { t } = useLocale();
  const open = activePanel === name;
  const panelId = useId();
  const host = useRef(null), trigger = useRef(null), panel = useRef(null);

  function close() {
    setActivePanel(null);
    trigger.current?.focus();
  }

  useEffect(() => {
    if (!open) return;
    panel.current?.focus();
    function dismiss(event) {
      if (host.current?.contains(event.target) || event.target.closest(".modal-backdrop")) return;
      setActivePanel(current => current === name ? null : current);
    }
    function escape(event) {
      if (event.key === "Escape" && !event.defaultPrevented && !document.querySelector(".modal-backdrop")) close();
    }
    document.addEventListener("pointerdown", dismiss);
    document.addEventListener("keydown", escape);
    return () => {
      document.removeEventListener("pointerdown", dismiss);
      document.removeEventListener("keydown", escape);
    };
  }, [open, name, setActivePanel]);

  return <div className="workspace-panel-control" ref={host}>
    <button type="button" className="job-notification-trigger" ref={trigger} title={title || label}
      aria-label={label} aria-haspopup="dialog" aria-expanded={open} aria-controls={panelId}
      onClick={() => setActivePanel(open ? null : name)}>
      {icon}
    </button>
    <section className={`job-notification-panel${wide ? " tab-settings-panel" : ""}`} role="dialog"
      aria-label={label} id={panelId} ref={panel} tabIndex={-1} hidden={!open}>
      <div className="job-notification-heading">
        <h2>{label}</h2>
        <button type="button" onClick={close} aria-label={t("Đóng {value1}", { value1: label.toLowerCase() })}><X size={16} /></button>
      </div>
      {(open || wide) && children}
    </section>
  </div>;
}
