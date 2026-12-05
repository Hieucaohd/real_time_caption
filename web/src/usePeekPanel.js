import { useEffect, useRef, useState } from "react";

export default function usePeekPanel(enabled) {
  const [open, setOpen] = useState(false);
  const root = useRef(null), panel = useRef(null), trigger = useRef(null);
  const pointerInside = useRef(false), closing = useRef(null);
  const pinned = useRef(false);

  function close() {
    clearTimeout(closing.current);
    pinned.current = false;
    setOpen(false);
  }

  function reveal() {
    clearTimeout(closing.current);
    setOpen(true);
  }

  function pin() {
    pinned.current = true;
    reveal();
  }

  function togglePin() {
    if (pinned.current) close();
    else pin();
  }

  useEffect(() => {
    if (!enabled) {
      pointerInside.current = false;
      close();
    }
    return () => clearTimeout(closing.current);
  }, [enabled]);

  useEffect(() => {
    if (!enabled || !open) return;
    function outside(event) {
      if (!root.current?.contains(event.target)) close();
    }
    document.addEventListener("pointerdown", outside);
    return () => document.removeEventListener("pointerdown", outside);
  }, [enabled, open]);

  const events = enabled ? {
    onPointerEnter(event) {
      if (event.pointerType === "touch") return;
      pointerInside.current = true;
      reveal();
    },
    onPointerLeave() {
      pointerInside.current = false;
      clearTimeout(closing.current);
      // Give the pointer time to cross the gap between the trigger and panel.
      closing.current = setTimeout(() => {
        if (!pinned.current && !panel.current?.contains(document.activeElement)) close();
      }, 150);
    },
    onBlur(event) {
      if (!pinned.current && !pointerInside.current && !root.current?.contains(event.relatedTarget)) close();
    },
    onKeyDown(event) {
      if (event.key !== "Escape" || !open || root.current?.querySelector(":popover-open")) return;
      event.stopPropagation();
      trigger.current?.focus();
      close();
    },
  } : {};

  return { open: enabled && open, root, panel, trigger, events, reveal, close, pin, togglePin };
}
