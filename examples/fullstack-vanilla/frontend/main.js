// Spanstack fullstack-vanilla frontend.
// The SDK is imported straight from the backend's /sdk mount (the real
// packages/spanstack-frontend/js sources) — no npm install, no build step.
import { createClient, createForm, localStorageTokenStore } from '/sdk/client/src/index.js';
import { createAuth } from '/sdk/auth/src/index.js';

const client = createClient({ baseUrl: '', tokenStore: localStorageTokenStore() });
const auth = createAuth(client);

const $ = (selector) => document.querySelector(selector);

function showFieldErrors(form, errors) {
  for (const el of form.querySelectorAll('[data-error-for]')) {
    el.textContent = errors[el.dataset.errorFor] ?? '';
  }
}

// --- auth -------------------------------------------------------------------
let mode = 'login';
const authFormEl = $('#auth-form');
const authForm = createForm({
  initialValues: { name: '', email: '', password: '' },
  onSubmit: async (values) => {
    if (mode === 'register') await auth.register(values);
    else await auth.login({ email: values.email, password: values.password });
  },
});
authFormEl.addEventListener('input', (event) => authForm.handleChange(event));
authFormEl.addEventListener('submit', async (event) => {
  $('#auth-error').textContent = '';
  await authForm.submit(event);
  showFieldErrors(authFormEl, authForm.errors);
  if (authForm.submitError) {
    $('#auth-error').textContent = authForm.submitError.message ?? 'Something went wrong';
  }
});
$('#auth-switch').addEventListener('click', () => {
  mode = mode === 'login' ? 'register' : 'login';
  $('#auth-title').textContent = mode === 'login' ? 'Log in' : 'Register';
  $('#auth-submit').textContent = mode === 'login' ? 'Log in' : 'Create account';
  $('#auth-switch').textContent = mode === 'login' ? 'Register' : 'Log in';
  $('#auth-switch-text').textContent =
    mode === 'login' ? 'No account yet?' : 'Already have an account?';
  $('#name-field').hidden = mode === 'login';
});

// --- notes ------------------------------------------------------------------
async function loadNotes() {
  const { notes } = await client.get('/api/notes');
  const list = $('#notes');
  list.replaceChildren();
  $('#notes-empty').hidden = notes.length > 0;
  for (const note of notes) {
    const item = document.createElement('li');
    const text = document.createElement('div');
    const title = document.createElement('strong');
    title.textContent = note.title;
    const body = document.createElement('p');
    body.className = 'note-body';
    body.textContent = note.body;
    text.append(title, body);
    const spacer = document.createElement('span');
    spacer.className = 'spacer';
    const edit = document.createElement('button');
    edit.textContent = 'Edit';
    edit.addEventListener('click', async () => {
      const nextTitle = prompt('Note title', note.title);
      if (!nextTitle) return;
      await client.put(`/api/notes/${note.id}`, { title: nextTitle, body: note.body });
      loadNotes();
    });
    const remove = document.createElement('button');
    remove.textContent = 'Delete';
    remove.className = 'danger';
    remove.addEventListener('click', async () => {
      await client.delete(`/api/notes/${note.id}`);
      loadNotes();
    });
    item.append(text, spacer, edit, remove);
    list.append(item);
  }
}

const noteFormEl = $('#note-form');
const noteForm = createForm({
  initialValues: { title: '', body: '' },
  onSubmit: async (values) => {
    await client.post('/api/notes', values);
    noteForm.reset();
    noteFormEl.reset();
    await loadNotes();
  },
});
noteFormEl.addEventListener('input', (event) => noteForm.handleChange(event));
noteFormEl.addEventListener('submit', async (event) => {
  $('#note-error').textContent = '';
  await noteForm.submit(event);
  showFieldErrors(noteFormEl, noteForm.errors);
  if (noteForm.submitError) {
    $('#note-error').textContent = noteForm.submitError.message ?? 'Something went wrong';
  }
});

// --- session rendering --------------------------------------------------------
function renderSession(state) {
  const session = $('#session');
  session.replaceChildren();
  $('#auth-panel').hidden = state.isAuthenticated;
  $('#notes-panel').hidden = !state.isAuthenticated;
  if (state.isAuthenticated && state.user) {
    const label = document.createElement('span');
    label.textContent = `${state.user.name} (${state.user.email})`;
    const logout = document.createElement('button');
    logout.textContent = 'Log out';
    logout.addEventListener('click', () => auth.logout());
    session.append(label, logout);
    loadNotes().catch(() => {});
  }
}
auth.subscribe(renderSession);
auth.init();

// --- websocket echo -----------------------------------------------------------
const wsLog = $('#ws-log');
function logWs(text) {
  const item = document.createElement('li');
  item.textContent = text;
  wsLog.prepend(item);
  while (wsLog.children.length > 8) wsLog.lastChild.remove();
}
const ws = client.websocket('/ws', {
  onOpen: () => logWs('connected'),
  onMessage: (data) => logWs(`← ${typeof data === 'string' ? data : JSON.stringify(data)}`),
  onClose: () => logWs('disconnected (reconnecting…)'),
});
function sendWs() {
  const input = $('#ws-input');
  if (!input.value.trim()) return;
  ws.send(input.value);
  logWs(`→ ${input.value}`);
  input.value = '';
}
$('#ws-send').addEventListener('click', sendWs);
$('#ws-input').addEventListener('keydown', (event) => {
  if (event.key === 'Enter') sendWs();
});

// --- server-sent events -------------------------------------------------------
client.events('/api/events', {
  events: {
    tick: (data) => {
      $('#sse-status').textContent = `Last tick: ${data.tick} (every 2s from /api/events)`;
    },
  },
  onError: () => {
    $('#sse-status').textContent = 'SSE connection interrupted; browser will reconnect.';
  },
});
