// Studio UI locales. Global default: English ("en"). es/ar/fa/ps are
// supported options (ar/fa/ps are RTL); switching sets <html lang/dir>
// and re-renders the shell strings tagged with data-i18n.
export const DEFAULT_LOCALE = "en";
export const SUPPORTED_LOCALES = ["en", "es", "ar", "fa", "ps"];
export const LOCALE_LABELS = {
  en: "English", es: "Español", ar: "العربية", fa: "فارسی", ps: "پښتو",
};
const RTL_LOCALES = new Set(["ar", "fa", "ps", "ur", "he", "yi", "dv", "ckb", "sd", "ug"]);

export const MESSAGES = {
  en: { slogan: "Build Anything. Connect Everything.", quickOpen: "Quick Open",
    commands: "Commands", save: "Save", language: "Language", settings: "Settings" },
  es: { slogan: "Crea cualquier cosa. Conecta todo.", quickOpen: "Apertura rápida",
    commands: "Comandos", save: "Guardar", language: "Idioma", settings: "Ajustes" },
  ar: { slogan: "ابنِ أي شيء. صِل كل شيء.", quickOpen: "فتح سريع",
    commands: "الأوامر", save: "حفظ", language: "اللغة", settings: "الإعدادات" },
  fa: { slogan: "هر چیزی بسازید. همه را وصل کنید.", quickOpen: "باز کردن سریع",
    commands: "فرمان‌ها", save: "ذخیره", language: "زبان", settings: "تنظیمات" },
  ps: { slogan: "هر څه جوړ کړئ. هر څه وصل کړئ.", quickOpen: "ګړندی پرانیستل",
    commands: "امرونه", save: "خوندي کول", language: "ژبه", settings: "ترتیبات" },
};

export function normalizeLocale(locale) {
  const base = String(locale || "").trim().toLowerCase().replace(/_/g, "-").split("-")[0];
  return SUPPORTED_LOCALES.includes(base) ? base : DEFAULT_LOCALE;
}
export function directionFor(locale) {
  return RTL_LOCALES.has(normalizeLocale(locale)) ? "rtl" : "ltr";
}

/** Set document lang/dir + translate [data-i18n] shell strings. */
export function applyLocale(locale, doc = globalThis.document) {
  const resolved = normalizeLocale(locale);
  const el = doc?.documentElement;
  if (el) { el.lang = resolved; el.dir = directionFor(resolved); }
  const strings = MESSAGES[resolved] || MESSAGES[DEFAULT_LOCALE];
  doc?.querySelectorAll?.("[data-i18n]").forEach((node) => {
    const text = strings[node.dataset.i18n];
    if (text) node.textContent = text;
  });
  const switcher = doc?.getElementById?.("locale-switcher");
  if (switcher) switcher.value = resolved;
  return resolved;
}
