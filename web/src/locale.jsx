import { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import messages from "./messages.json";

const storageKey = "rtc-language";
const supported = (value) => value === "vi" || value === "en";
const LocaleContext = createContext(null);

function readLanguage() {
  const saved = localStorage.getItem(storageKey);
  return supported(saved) ? saved : "vi";
}

export function LocaleProvider({ children }) {
  const [language, setLanguage] = useState(readLanguage);
  const selectLanguage = useCallback((value) => {
    if (supported(value)) setLanguage(value);
  }, []);
  useEffect(() => {
    function syncLanguage(event) {
      if (event.key === storageKey && supported(event.newValue)) setLanguage(event.newValue);
    }
    window.addEventListener("storage", syncLanguage);
    return () => window.removeEventListener("storage", syncLanguage);
  }, []);

  useEffect(() => {
    document.documentElement.lang = language;
    localStorage.setItem(storageKey, language);
  }, [language]);

  const locale = useMemo(() => ({
    language,
    setLanguage: selectLanguage,
    t(message, values) {
      if (typeof message !== "string") return message;
      const translated = Object.hasOwn(messages[language], message) ? messages[language][message] : message;
      return values ? translated.replace(/\{(\w+)\}/g, (match, key) => values[key] ?? match) : translated;
    },
  }), [language, selectLanguage]);

  return <LocaleContext.Provider value={locale}>{children}</LocaleContext.Provider>;
}

export function useLocale() {
  return useContext(LocaleContext);
}
