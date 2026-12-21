// Studio shell + visual-model locale defaults (global: en default).
import assert from 'node:assert/strict';
import { test } from 'node:test';
import {
  DEFAULT_LOCALE, MESSAGES, SUPPORTED_LOCALES, applyLocale, directionFor,
  normalizeLocale,
} from '../../../spanstack-studio/src/spanstack_studio/static/i18n.js';
import {
  blankProject, normalizeProject, renderDocument,
} from '../../../spanstack-studio/src/spanstack_studio/static/visual-model.js';

test('studio i18n: en default, switcher locales, rtl for ar/fa/ps', () => {
  assert.equal(DEFAULT_LOCALE, 'en');
  assert.deepEqual(SUPPORTED_LOCALES, ['en', 'es', 'ar', 'fa', 'ps']);
  for (const loc of SUPPORTED_LOCALES) assert.ok(MESSAGES[loc].slogan, loc);
  assert.equal(normalizeLocale('fa-AF'), 'fa');
  assert.equal(normalizeLocale('xx'), 'en');
  assert.equal(directionFor('ar'), 'rtl');
  assert.equal(directionFor('en'), 'ltr');
  const nodes = [{ dataset: { i18n: 'save' }, textContent: 'Save' }];
  const doc = {
    documentElement: { lang: '', dir: '' },
    querySelectorAll: () => nodes,
    getElementById: () => ({ value: '' }),
  };
  assert.equal(applyLocale('fa', doc), 'fa');
  assert.deepEqual(doc.documentElement, { lang: 'fa', dir: 'rtl' });
  assert.equal(nodes[0].textContent, MESSAGES.fa.save);
  applyLocale(undefined, doc);
  assert.deepEqual(doc.documentElement, { lang: 'en', dir: 'ltr' });
});

test('visual projects: locale defaults en, generated doc lang/dir', () => {
  const project = blankProject('Demo', 'landing');
  assert.equal(project.locale, 'en');
  assert.equal(normalizeProject({ name: 'X' }).locale, 'en');
  assert.equal(normalizeProject({ name: 'X', locale: 'ps' }).locale, 'ps');
  const en = renderDocument(project.pages[0], project.theme, {});
  assert.match(en, /<html lang="en" dir="ltr">/);
  const fa = renderDocument(project.pages[0], project.theme, { locale: 'fa' });
  assert.match(fa, /<html lang="fa" dir="rtl">/);
});
