// @spanstack/i18n — locale helpers for generated frontends.
//
// Global by default: DEFAULT_LOCALE is "en". Other locales (es, ar, fa,
// ps, ...) are supported options, never the default. RTL locales
// (ar/fa/ps/ur/he/...) flip document direction via applyLocale().

export const DEFAULT_LOCALE = 'en';
export const SUPPORTED_LOCALES = ['en', 'es', 'ar', 'fa', 'ps'];
export const LOCALE_LABELS = {
  en: 'English', es: 'Español', ar: 'العربية', fa: 'فارسی', ps: 'پښتو',
};
export const RTL_LOCALES = new Set(
  ['ar', 'fa', 'ps', 'ur', 'he', 'yi', 'dv', 'ckb', 'sd', 'ug'],
);

// Sample strings shipped in generated templates; extend per app.
export const SAMPLE_MESSAGES = {
  en: { welcome: 'Welcome', language: 'Language' },
  es: { welcome: 'Bienvenido', language: 'Idioma' },
  ar: { welcome: 'مرحبا', language: 'اللغة' },
  fa: { welcome: 'خوش آمدید', language: 'زبان' },
  ps: { welcome: 'ښه راغلاست', language: 'ژبه' },
};

const LOCALE_RE = /^[A-Za-z]{2,3}(-[A-Za-z0-9]{2,8})*$/;

/** Canonical tag ("EN_us" -> "en-US"); invalid/empty -> default ("en"). */
export function normalizeLocale(locale, fallback = DEFAULT_LOCALE) {
  if (!locale || !LOCALE_RE.test(String(locale).trim().replace(/_/g, '-'))) {
    return fallback;
  }
  const parts = String(locale).trim().replace(/_/g, '-').split('-');
  return [parts[0].toLowerCase(),
    ...parts.slice(1).map((p) => (p.length === 2 ? p.toUpperCase() : p))].join('-');
}

export function baseLocale(locale) {
  return normalizeLocale(locale).split('-')[0];
}

export function isRtl(locale) {
  return RTL_LOCALES.has(baseLocale(locale));
}

export function directionFor(locale) {
  return isRtl(locale) ? 'rtl' : 'ltr';
}

/** Best supported match for `requested` (exact, then base), else "en". */
export function resolveLocale(requested, supported = SUPPORTED_LOCALES) {
  const wanted = normalizeLocale(requested, '');
  if (!wanted) return DEFAULT_LOCALE;
  const normalized = supported.map((s) => normalizeLocale(s));
  if (normalized.includes(wanted)) return wanted;
  const base = wanted.split('-')[0];
  return normalized.includes(base) ? base : DEFAULT_LOCALE;
}

/**
 * Apply a locale to a document: sets <html lang> and <html dir>
 * (document.documentElement.lang / .dir). Returns the resolved locale.
 * Safe no-op (returns resolved locale) without a DOM (SSR/tests).
 */
export function applyLocale(locale, doc = globalThis.document) {
  const resolved = resolveLocale(locale);
  const el = doc?.documentElement;
  if (el) {
    el.lang = resolved;
    el.dir = directionFor(resolved);
  }
  return resolved;
}

/**
 * Tiny translator: t(key) with fallback to the default locale, then key.
 * setLocale() switches easily and (in a browser) updates lang/dir.
 */
export function createI18n({
  locale = DEFAULT_LOCALE,
  messages = SAMPLE_MESSAGES,
  fallbackLocale = DEFAULT_LOCALE,
  document: doc,
} = {}) {
  let current = resolveLocale(locale, Object.keys(messages));
  const listeners = new Set();
  return {
    get locale() { return current; },
    get dir() { return directionFor(current); },
    get supportedLocales() { return Object.keys(messages); },
    t(key) {
      return messages[current]?.[key]
        ?? messages[baseLocale(current)]?.[key]
        ?? messages[fallbackLocale]?.[key]
        ?? key;
    },
    setLocale(next) {
      current = resolveLocale(next, Object.keys(messages));
      applyLocale(current, doc ?? globalThis.document);
      for (const fn of listeners) fn(current);
      return current;
    },
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
  };
}

/** HTML for a <select> language switcher (generated templates). */
export function languageSwitcherHtml({
  current = DEFAULT_LOCALE,
  supported = SUPPORTED_LOCALES,
  id = 'locale-switcher',
} = {}) {
  const cur = resolveLocale(current, supported);
  const label = SAMPLE_MESSAGES[baseLocale(cur)]?.language ?? 'Language';
  const options = supported.map((raw) => {
    const loc = normalizeLocale(raw);
    const name = LOCALE_LABELS[baseLocale(loc)] ?? loc;
    return `<option value="${loc}"${loc === cur ? ' selected' : ''}>${name}</option>`;
  }).join('');
  return `<label>${label} <select id="${id}" aria-label="${label}">${options}</select></label>`;
}

/**
 * Wire a switcher element (from languageSwitcherHtml) to an i18n instance:
 * on change, setLocale() updates translations + document lang/dir.
 */
export function bindLanguageSwitcher(element, i18n) {
  if (!element?.addEventListener || !i18n?.setLocale) return () => {};
  element.value = i18n.locale;
  const onChange = () => i18n.setLocale(element.value);
  element.addEventListener('change', onChange);
  return () => element.removeEventListener?.('change', onChange);
}

export default createI18n;
