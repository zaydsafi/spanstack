# @spanstack/i18n

Locale helpers for generated Spanstack frontends. **Default locale is
English (`en`)**; `es`, `ar`, `fa` and `ps` ship as sample supported
locales (add any BCP-47 tag per app).

```js
import { createI18n, languageSwitcherHtml, bindLanguageSwitcher } from '@spanstack/i18n';

const i18n = createI18n();              // locale: "en", dir: "ltr"
document.body.insertAdjacentHTML('beforeend', languageSwitcherHtml());
bindLanguageSwitcher(document.getElementById('locale-switcher'), i18n);
i18n.setLocale('fa');                   // <html lang="fa" dir="rtl">
i18n.t('welcome');                      // sample strings; pass your own messages
```

`applyLocale(locale)` sets `document.documentElement.lang` / `.dir`
(`rtl` for ar/fa/ps/ur/he/...). Generated templates should render
`<html lang="en" dir="ltr">` initially.
