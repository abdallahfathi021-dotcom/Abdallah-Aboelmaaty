import { useCallback, useEffect, useMemo, useState, type ReactNode } from "react";
import { I18nContext, type I18n } from "./context";
import { messages, type Language, type MessageKey } from "./messages";

const STORAGE_KEY = "language";

function initialLanguage(): Language {
  const stored = window.localStorage.getItem(STORAGE_KEY);
  if (stored === "en" || stored === "ar") return stored;
  return navigator.language.toLowerCase().startsWith("ar") ? "ar" : "en";
}

export function I18nProvider({
  children,
  language: fixed,
}: {
  children: ReactNode;
  // Tests pass a fixed language; the app picks it from storage or the browser.
  language?: Language;
}) {
  const [language, setLanguageState] = useState<Language>(() => fixed ?? initialLanguage());
  const dir = language === "ar" ? "rtl" : "ltr";

  useEffect(() => {
    document.documentElement.lang = language;
    document.documentElement.dir = dir;
  }, [language, dir]);

  const setLanguage = useCallback((next: Language) => {
    window.localStorage.setItem(STORAGE_KEY, next);
    setLanguageState(next);
  }, []);

  const value = useMemo<I18n>(() => {
    const table = messages[language];
    return {
      language,
      dir,
      // Latin digits in both languages, so numbers read the same as the
      // container numbers next to them.
      locale: language === "ar" ? "ar-EG-u-nu-latn" : "en-GB",
      setLanguage,
      t: (key: MessageKey, params?: Record<string, string | number>) =>
        table[key].replace(/\{(\w+)\}/g, (match, name: string) =>
          params && name in params ? String(params[name]) : match,
        ),
      name: (item: { name: string; name_ar: string }) =>
        language === "ar" ? item.name_ar : item.name,
    };
  }, [language, dir, setLanguage]);

  return <I18nContext value={value}>{children}</I18nContext>;
}
