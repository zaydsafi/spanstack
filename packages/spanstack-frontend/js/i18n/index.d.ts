// Type declarations for @spanstack/i18n.
export declare const DEFAULT_LOCALE: 'en';
export declare const SUPPORTED_LOCALES: string[];
export declare const LOCALE_LABELS: Record<string, string>;
export declare const RTL_LOCALES: Set<string>;
export declare const SAMPLE_MESSAGES: Record<string, Record<string, string>>;
export declare function normalizeLocale(locale?: string | null, fallback?: string): string;
export declare function baseLocale(locale?: string | null): string;
export declare function isRtl(locale?: string | null): boolean;
export declare function directionFor(locale?: string | null): 'ltr' | 'rtl';
export declare function resolveLocale(requested?: string | null, supported?: string[]): string;
export declare function applyLocale(locale?: string | null, doc?: Document): string;
export interface I18n {
  readonly locale: string;
  readonly dir: 'ltr' | 'rtl';
  readonly supportedLocales: string[];
  t(key: string): string;
  setLocale(next: string): string;
  subscribe(fn: (locale: string) => void): () => void;
}
export declare function createI18n(options?: {
  locale?: string;
  messages?: Record<string, Record<string, string>>;
  fallbackLocale?: string;
  document?: Document;
}): I18n;
export declare function languageSwitcherHtml(options?: {
  current?: string; supported?: string[]; id?: string;
}): string;
export declare function bindLanguageSwitcher(
  element: HTMLSelectElement, i18n: I18n,
): () => void;
export default createI18n;
