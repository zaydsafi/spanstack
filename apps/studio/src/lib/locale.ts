// Studio UI locale. Global default: English ("en"); es/ar/fa/ps are
// supported options (ar/fa/ps are RTL). Switching sets <html lang/dir>.
export const DEFAULT_LOCALE = "en";
export const SUPPORTED_LOCALES = ["en", "es", "ar", "fa", "ps"] as const;
export type Locale = (typeof SUPPORTED_LOCALES)[number];
export const LOCALE_LABELS: Record<Locale, string> = {
  en: "English",
  es: "Español",
  ar: "العربية",
  fa: "فارسی",
  ps: "پښتو",
};
const RTL_LOCALES: ReadonlySet<string> = new Set([
  "ar", "fa", "ps", "ur", "he", "yi", "dv", "ckb", "sd", "ug",
]);

export function normalizeLocale(locale: string | null | undefined): Locale {
  const base = (locale ?? "").trim().toLowerCase().replace(/_/g, "-").split("-")[0];
  return (SUPPORTED_LOCALES as readonly string[]).includes(base)
    ? (base as Locale)
    : DEFAULT_LOCALE;
}

export function directionFor(locale: string): "ltr" | "rtl" {
  return RTL_LOCALES.has(normalizeLocale(locale)) ? "rtl" : "ltr";
}

/** Set document.documentElement.lang / .dir; returns the resolved locale. */
export function applyLocale(locale: string): Locale {
  const resolved = normalizeLocale(locale);
  document.documentElement.lang = resolved;
  document.documentElement.dir = directionFor(resolved);
  return resolved;
}
