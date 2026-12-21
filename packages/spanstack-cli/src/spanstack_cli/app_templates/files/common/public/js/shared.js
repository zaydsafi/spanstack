// Shared frontend shell for __APP_TITLE__ — built with Spanstack.
// Uses the real @spanstack/client + @spanstack/auth + @spanstack/i18n
// SDK sources served by the backend at /sdk/... (no build step).
import { createClient, localStorageTokenStore } from '/sdk/client/src/index.js';
import { createAuth } from '/sdk/auth/src/index.js';
import { applyLocale, createI18n } from '/sdk/i18n/src/index.js';

export const client = createClient({ baseUrl: '', tokenStore: localStorageTokenStore() });
export const auth = createAuth(client);
export const api = client;

// Shell strings in 4 starter locales (en/es/ar/fa). Template content
// strings are English starter copy — extend MESSAGES per app; the
// backend i18n package supports 14 locales.
export const MESSAGES = {
  en: {
    language: 'Language', login: 'Log in', register: 'Register', logout: 'Log out',
    name: 'Name', email: 'Email', password: 'Password', welcome: 'Welcome back',
    createAccount: 'Create your account', notifications: 'Notifications',
    markAllRead: 'Mark all read', noNotifications: 'No notifications yet.',
    loading: 'Loading…', save: 'Save', cancel: 'Cancel', search: 'Search',
  },
  es: {
    language: 'Idioma', login: 'Iniciar sesión', register: 'Registrarse', logout: 'Cerrar sesión',
    name: 'Nombre', email: 'Correo', password: 'Contraseña', welcome: 'Bienvenido de nuevo',
    createAccount: 'Crea tu cuenta', notifications: 'Notificaciones',
    markAllRead: 'Marcar todo leído', noNotifications: 'Sin notificaciones.',
    loading: 'Cargando…', save: 'Guardar', cancel: 'Cancelar', search: 'Buscar',
  },
  ar: {
    language: 'اللغة', login: 'تسجيل الدخول', register: 'إنشاء حساب', logout: 'تسجيل الخروج',
    name: 'الاسم', email: 'البريد الإلكتروني', password: 'كلمة المرور', welcome: 'مرحباً بعودتك',
    createAccount: 'أنشئ حسابك', notifications: 'الإشعارات',
    markAllRead: 'تحديد الكل كمقروء', noNotifications: 'لا توجد إشعارات بعد.',
    loading: 'جارٍ التحميل…', save: 'حفظ', cancel: 'إلغاء', search: 'بحث',
  },
  fa: {
    language: 'زبان', login: 'ورود', register: 'ثبت‌نام', logout: 'خروج',
    name: 'نام', email: 'ایمیل', password: 'گذرواژه', welcome: 'خوش برگشتید',
    createAccount: 'حساب خود را بسازید', notifications: 'اعلان‌ها',
    markAllRead: 'همه را خوانده علامت بزن', noNotifications: 'هنوز اعلانی نیست.',
    loading: 'در حال بارگذاری…', save: 'ذخیره', cancel: 'لغو', search: 'جستجو',
  },
};

const storedLocale = localStorage.getItem('spanstack-locale') || 'en';
export const i18n = createI18n({ locale: storedLocale, messages: MESSAGES, fallbackLocale: 'en' });
export const t = (key) => i18n.t(key);

export function esc(value) {
  return String(value ?? '').replace(/[&<>"']/g, (ch) => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
  }[ch]));
}

let toastTimer = null;
export function toast(message, isError = false) {
  const el = document.getElementById('toast');
  el.textContent = message;
  el.classList.toggle('is-error', isError);
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { el.hidden = true; }, 4200);
}

export function errorText(error) {
  if (error?.errors) {
    return Object.values(error.errors).flat().join(' ') || error.message;
  }
  return error?.message || 'Something went wrong. Please try again.';
}

export async function me() {
  const data = await api.get('/api/me');
  return data.profile;
}

function applyShellLocale() {
  applyLocale(i18n.locale);
  document.querySelectorAll('[data-i18n]').forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  const switcher = document.getElementById('language-switcher');
  if (switcher) switcher.value = i18n.locale;
}

function bindLanguageSwitcher(onChange) {
  const switcher = document.getElementById('language-switcher');
  switcher.addEventListener('change', () => {
    i18n.setLocale(switcher.value);
    localStorage.setItem('spanstack-locale', switcher.value);
    applyShellLocale();
    onChange();
  });
}

function renderSession(profile, onLogout) {
  const el = document.getElementById('session');
  if (!profile) {
    el.innerHTML = '';
    return;
  }
  el.innerHTML = `
    <button id="bell" class="btn btn-ghost btn-small" type="button"
      aria-label="${esc(t('notifications'))}">🔔 <span id="bell-count"></span></button>
    <span>${esc(profile.display_name || profile.name)}
      <span class="badge">${esc(profile.role)}</span></span>
    <button id="logout" class="btn btn-ghost btn-small" type="button">${esc(t('logout'))}</button>`;
  document.getElementById('logout').addEventListener('click', async () => {
    await auth.logout().catch(() => {});
    onLogout();
  });
  document.getElementById('bell').addEventListener('click', () => showNotifications());
  refreshBell();
}

export async function refreshBell() {
  try {
    const data = await api.get('/api/notifications');
    const badge = document.getElementById('bell-count');
    if (badge) badge.textContent = data.unread ? String(data.unread) : '';
  } catch { /* signed out */ }
}

export async function showNotifications() {
  const app = document.getElementById('app');
  const data = await api.get('/api/notifications');
  app.innerHTML = `
    <div class="row spread"><h2>${esc(t('notifications'))}</h2>
      <button id="read-all" class="btn btn-ghost btn-small">${esc(t('markAllRead'))}</button></div>
    ${data.notifications.length ? data.notifications.map((n) => `
      <article class="card">
        <div class="row spread"><strong>${esc(n.title)}</strong>
          ${n.read ? '' : '<span class="badge badge-ok">new</span>'}</div>
        <p class="muted">${esc(n.body)}</p>
        <small class="muted">${esc(new Date(n.created_at).toLocaleString())}</small>
      </article>`).join('') : `<p class="muted">${esc(t('noNotifications'))}</p>`}`;
  document.getElementById('read-all').addEventListener('click', async () => {
    await api.post('/api/notifications/read-all', {});
    refreshBell();
    showNotifications();
  });
}

/** Set the top navigation: [{id, label}] + click handler. */
export function setNav(items, activeId, onSelect) {
  const nav = document.getElementById('main-nav');
  nav.innerHTML = items.map((item) => `
    <button type="button" data-nav="${esc(item.id)}"
      class="${item.id === activeId ? 'is-active' : ''}">${esc(item.label)}</button>`).join('');
  nav.querySelectorAll('[data-nav]').forEach((btn) => {
    btn.addEventListener('click', () => onSelect(btn.dataset.nav));
  });
}

function renderAuth(onDone, heroHtml) {
  const app = document.getElementById('app');
  let mode = 'login';
  const draw = () => {
    app.innerHTML = `
      <section class="auth-layout">
        <div class="hero">${heroHtml}</div>
        <div class="card">
          <div class="tabs" role="tablist">
            <button class="tab ${mode === 'login' ? 'is-active' : ''}" data-mode="login">${esc(t('login'))}</button>
            <button class="tab ${mode === 'register' ? 'is-active' : ''}" data-mode="register">${esc(t('register'))}</button>
          </div>
          <h2>${esc(mode === 'login' ? t('welcome') : t('createAccount'))}</h2>
          <form id="auth-form" novalidate>
            ${mode === 'register' ? `
            <label class="field"><span>${esc(t('name'))}</span>
              <input name="name" autocomplete="name" required /></label>` : ''}
            <label class="field"><span>${esc(t('email'))}</span>
              <input name="email" type="email" autocomplete="email" required /></label>
            <label class="field"><span>${esc(t('password'))}</span>
              <input name="password" type="password"
                autocomplete="${mode === 'login' ? 'current-password' : 'new-password'}"
                required minlength="8" /></label>
            <p class="field-error" id="auth-error"></p>
            <button class="btn" type="submit" style="width:100%">
              ${esc(mode === 'login' ? t('login') : t('register'))}</button>
          </form>
          <p class="muted" style="font-size:.85rem">
            Demo mode: start with <code>SPANSTACK_SEED_DEMO=1</code> and use the
            demo accounts from the README.</p>
        </div>
      </section>`;
    app.querySelectorAll('[data-mode]').forEach((btn) => {
      btn.addEventListener('click', () => { mode = btn.dataset.mode; draw(); });
    });
    document.getElementById('auth-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      const form = new FormData(event.target);
      const payload = Object.fromEntries(form.entries());
      try {
        if (mode === 'register') await auth.register(payload);
        else await auth.login(payload);
        onDone();
      } catch (error) {
        document.getElementById('auth-error').textContent = errorText(error);
      }
    });
  };
  draw();
}

/**
 * Boot the template app.
 * options: { hero: html shown beside the auth form,
 *            render(profile): main view for signed-in users,
 *            renderGuest(): optional public view (adds a Log in button);
 *                           when omitted guests see the auth form }
 */
export async function boot({ hero, render, renderGuest }) {
  applyShellLocale();
  const start = async () => {
    let profile = null;
    try {
      profile = await me();
    } catch { profile = null; }
    renderSession(profile, start);
    if (profile) {
      await render(profile);
    } else if (renderGuest) {
      setNav([{ id: 'login', label: t('login') }], '', () => renderAuth(start, hero));
      await renderGuest(() => renderAuth(start, hero));
    } else {
      setNav([], '', () => {});
      renderAuth(start, hero);
    }
  };
  bindLanguageSwitcher(start);
  await start();
}
