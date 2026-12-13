import { createContext, useContext } from "react";
import type { Language, MessageKey } from "./messages";

export interface I18n {
  language: Language;
  dir: "ltr" | "rtl";
  locale: string;
  setLanguage: (language: Language) => void;
  t: (key: MessageKey, params?: Record<string, string | number>) => string;
  /** Picks name or name_ar from an API object. */
  name: (item: { name: string; name_ar: string }) => string;
}

export const I18nContext = createContext<I18n | null>(null);

export function useI18n(): I18n {
  const value = useContext(I18nContext);
  if (value === null) throw new Error("useI18n must be used inside I18nProvider");
  return value;
}
