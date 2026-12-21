// @spanstack/i18n + generated-template locale defaults.
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  DEFAULT_LOCALE, SAMPLE_MESSAGES, SUPPORTED_LOCALES, applyLocale,
  bindLanguageSwitcher, createI18n, directionFor, isRtl,
  languageSwitcherHtml, normalizeLocale, resolveLocale,
} from '../i18n/src/index.js';
import { generateNuxtPlugin } from '../nuxt/src/core.js';

const fakeDoc = () => ({ documentElement: { lang: '', dir: '' } });

test('i18n: default locale is English, ps/fa supported not default', () => {
  assert.equal(DEFAULT_LOCALE, 'en');
  assert.deepEqual(SUPPORTED_LOCALES, ['en', 'es', 'ar', 'fa', 'ps']);
  const i18n = createI18n({ document: fakeDoc() });
  assert.equal(i18n.locale, 'en');
  assert.equal(i18n.dir, 'ltr');
  assert.equal(i18n.t('welcome'), 'Welcome');
  for (const loc of ['es', 'ar', 'fa', 'ps']) assert.ok(SAMPLE_MESSAGES[loc].welcome);
});

test('i18n: switching sets document lang/dir, rtl for ar/fa/ps', () => {
  const doc = fakeDoc();
  const i18n = createI18n({ document: doc });
  assert.equal(i18n.setLocale('fa'), 'fa');
  assert.deepEqual(doc.documentElement, { lang: 'fa', dir: 'rtl' });
  assert.equal(i18n.t('welcome'), SAMPLE_MESSAGES.fa.welcome);
  i18n.setLocale('ar');
  assert.deepEqual(doc.documentElement, { lang: 'ar', dir: 'rtl' });
  i18n.setLocale('es-MX'); // resolves to base, back to ltr
  assert.deepEqual(doc.documentElement, { lang: 'es', dir: 'ltr' });
  i18n.setLocale('xx'); // unknown -> English default
  assert.deepEqual(doc.documentElement, { lang: 'en', dir: 'ltr' });
  assert.equal(applyLocale('ps', fakeDoc()), 'ps');
  assert.ok(isRtl('ps') && !isRtl('en'));
  assert.equal(directionFor('fa-AF'), 'rtl');
  assert.equal(normalizeLocale('EN_us'), 'en-US');
  assert.equal(resolveLocale(null), 'en');
});

test('i18n: language switcher html + binding', () => {
  const html = languageSwitcherHtml();
  assert.match(html, /id="locale-switcher"/);
  assert.match(html, /<option value="en" selected>English<\/option>/);
  for (const loc of ['es', 'ar', 'fa', 'ps']) assert.match(html, new RegExp(`value="${loc}"`));
  const doc = fakeDoc();
  const i18n = createI18n({ document: doc });
  const listeners = {};
  const el = {
    value: '',
    addEventListener: (ev, fn) => { listeners[ev] = fn; },
    removeEventListener: (ev) => { delete listeners[ev]; },
  };
  bindLanguageSwitcher(el, i18n);
  assert.equal(el.value, 'en');
  el.value = 'fa';
  listeners.change();
  assert.deepEqual(doc.documentElement, { lang: 'fa', dir: 'rtl' });
});

test('generated Nuxt plugin: en default, switcher locales, rtl handling', () => {
  const template = generateNuxtPlugin();
  assert.match(template, /setSpanstackLocale\('en'\)/);
  assert.match(template, /spanstackLocale: 'en'/);
  assert.match(template, /\["en","es","ar","fa","ps"\]/);
  assert.match(template, /document\.documentElement\.lang = resolved/);
  assert.match(template, /document\.documentElement\.dir/);
  assert.match(template, /'rtl' : 'ltr'/);
  const fa = generateNuxtPlugin({ locale: 'fa' });
  assert.match(fa, /setSpanstackLocale\('fa'\)/);
  assert.match(generateNuxtPlugin({ locale: 'bad locale!' }), /setSpanstackLocale\('en'\)/);
});
