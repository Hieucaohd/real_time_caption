import { useLocale } from "./locale";
import React, { useState } from "react";
import { Settings2 } from "lucide-react";
import JobNotifications from "./JobNotifications";
import ToolbarPopover from "./ToolbarPopover";
import "./job-notifications.css";

export default function WorkspacePanels({ label, settings, settingsSlotRef, ...notifications }) {
  const { t } = useLocale();
  const [activePanel, setActivePanel] = useState(null);
  const controller = { activePanel, setActivePanel };
  return <div className="workspace-panel-controls">
    <JobNotifications label={label} {...controller} {...notifications} />
    <ToolbarPopover name="settings" label={t("Cài đặt {label}", { label: label })} wide {...controller}
      icon={<Settings2 size={17} aria-hidden="true" />}>
      <div className="tab-settings-body">
        {settings}
        <div ref={settingsSlotRef} className="tab-settings-slot" />
      </div>
    </ToolbarPopover>
  </div>;
}
