// Spanstack Tasks frontend — vanilla JS, no build step.
// Uses the real @spanstack/client + @spanstack/auth SDK sources served by
// the backend under /sdk (ES modules, straight from the framework repo).
import { createClient, createForm, localStorageTokenStore } from '/sdk/client/src/index.js';
import { createAuth } from '/sdk/auth/src/index.js';

const client = createClient({ baseUrl: '', tokenStore: localStorageTokenStore() });
const auth = createAuth(client);

const $ = (selector) => document.querySelector(selector);

const STATUS_LABELS = { todo: 'To do', in_progress: 'In progress', done: 'Done' };
const PRIORITY_LABELS = { low: 'Low', medium: 'Medium', high: 'High' };

let toastTimer = null;
function toast(message) {
  const el = $('#toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => {
    el.hidden = true;
  }, 3200);
}

function showFieldErrors(formEl, errors) {
  for (const el of formEl.querySelectorAll('[data-error-for]')) {
    el.textContent = errors[el.dataset.errorFor] ?? '';
  }
}

function errorMessage(error, fallback) {
  return error?.message ?? fallback;
}

/* ------------------------------------------------------------------ auth */
let authMode = 'login';
const authFormEl = $('#auth-form');
const authForm = createForm({
  initialValues: { name: '', email: '', password: '' },
  onSubmit: async (values) => {
    if (authMode === 'register') {
      await auth.register(values);
      toast('Account created — welcome to Spanstack Tasks');
    } else {
      await auth.login({ email: values.email, password: values.password });
      toast('Welcome back');
    }
  },
});
authFormEl.addEventListener('input', (event) => authForm.handleChange(event));
authFormEl.addEventListener('submit', async (event) => {
  $('#auth-error').textContent = '';
  const submit = $('#auth-submit');
  submit.disabled = true;
  submit.textContent = authMode === 'register' ? 'Creating account…' : 'Logging in…';
  try {
    await authForm.submit(event);
    showFieldErrors(authFormEl, authForm.errors);
    if (authForm.submitError) {
      $('#auth-error').textContent = errorMessage(
        authForm.submitError,
        'Authentication failed. Please try again.',
      );
    }
  } finally {
    submit.disabled = false;
    submit.textContent = authMode === 'register' ? 'Create account' : 'Log in';
  }
});

function setAuthMode(mode) {
  authMode = mode;
  $('#tab-login').classList.toggle('is-active', mode === 'login');
  $('#tab-register').classList.toggle('is-active', mode === 'register');
  $('#name-field').hidden = mode === 'login';
  $('#auth-title').textContent = mode === 'login' ? 'Welcome back' : 'Create your account';
  $('#auth-subtitle').textContent =
    mode === 'login'
      ? 'Log in to manage your tasks.'
      : 'Register once — your tasks stay private to your account.';
  $('#auth-submit').textContent = mode === 'login' ? 'Log in' : 'Create account';
  $('#auth-error').textContent = '';
  showFieldErrors(authFormEl, {});
}
$('#tab-login').addEventListener('click', () => setAuthMode('login'));
$('#tab-register').addEventListener('click', () => setAuthMode('register'));

/* ----------------------------------------------------------------- tasks */
const state = {
  page: 1,
  perPage: 10,
  pages: 1,
  total: 0,
  editingId: null,
  deletingId: null,
};

function queryParams() {
  const params = { page: state.page, per_page: state.perPage, sort: $('#sort').value };
  const search = $('#search').value.trim();
  if (search) params.search = search;
  const status = $('#filter-status').value;
  if (status) params.status = status;
  const priority = $('#filter-priority').value;
  if (priority) params.priority = priority;
  return params;
}

function formatDate(value) {
  if (!value) return '';
  const date = new Date(`${value}T00:00:00`);
  return Number.isNaN(date.getTime())
    ? value
    : date.toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

function isOverdue(task) {
  if (!task.due_date || task.status === 'done') return false;
  const today = new Date();
  today.setHours(0, 0, 0, 0);
  return new Date(`${task.due_date}T00:00:00`) < today;
}

function renderStats(counts) {
  const stats = $('#stats');
  stats.replaceChildren();
  const items = [
    [counts.total, 'Total'],
    [counts.todo, 'To do'],
    [counts.in_progress, 'Doing'],
    [counts.done, 'Done'],
  ];
  for (const [value, label] of items) {
    const box = document.createElement('div');
    box.className = 'stat';
    const strong = document.createElement('strong');
    strong.textContent = String(value);
    const span = document.createElement('span');
    span.textContent = label;
    box.append(strong, span);
    stats.append(box);
  }
}

async function loadStats() {
  try {
    const [all, todo, doing, done] = await Promise.all([
      client.get('/api/tasks', { query: { per_page: 1 } }),
      client.get('/api/tasks', { query: { per_page: 1, status: 'todo' } }),
      client.get('/api/tasks', { query: { per_page: 1, status: 'in_progress' } }),
      client.get('/api/tasks', { query: { per_page: 1, status: 'done' } }),
    ]);
    renderStats({
      total: all.pagination.total,
      todo: todo.pagination.total,
      in_progress: doing.pagination.total,
      done: done.pagination.total,
    });
  } catch {
    /* stats are decorative; the list error surface reports failures */
  }
}

function taskCard(task) {
  const card = document.createElement('article');
  card.className = `task${task.status === 'done' ? ' is-done' : ''}`;

  const toggle = document.createElement('button');
  toggle.type = 'button';
  toggle.className = 'toggle';
  toggle.textContent = task.status === 'done' ? '✓' : '';
  toggle.title = task.status === 'done' ? 'Mark as to do' : 'Mark as done';
  toggle.setAttribute('aria-label', toggle.title);
  toggle.addEventListener('click', async () => {
    toggle.disabled = true;
    try {
      await client.post(`/api/tasks/${task.id}/toggle`, {});
      toast(task.status === 'done' ? 'Task reopened' : 'Task completed');
      await refresh();
    } catch (error) {
      $('#list-error').textContent = errorMessage(error, 'Could not update the task.');
      toggle.disabled = false;
    }
  });

  const body = document.createElement('div');
  const title = document.createElement('div');
  title.className = 'task-title';
  title.textContent = task.title;
  body.append(title);
  if (task.description) {
    const desc = document.createElement('p');
    desc.className = 'task-desc';
    desc.textContent = task.description;
    body.append(desc);
  }
  const meta = document.createElement('div');
  meta.className = 'task-meta';
  const status = document.createElement('span');
  status.className = `badge badge-status-${task.status}`;
  status.textContent = STATUS_LABELS[task.status] ?? task.status;
  const priority = document.createElement('span');
  priority.className = `badge badge-priority-${task.priority}`;
  priority.textContent = `${PRIORITY_LABELS[task.priority] ?? task.priority} priority`;
  meta.append(status, priority);
  if (task.due_date) {
    const due = document.createElement('span');
    due.className = `task-date${isOverdue(task) ? ' is-overdue' : ''}`;
    due.textContent = `${isOverdue(task) ? 'Overdue · ' : 'Due '}${formatDate(task.due_date)}`;
    meta.append(due);
  }
  body.append(meta);

  const actions = document.createElement('div');
  actions.className = 'task-actions';
  const edit = document.createElement('button');
  edit.type = 'button';
  edit.className = 'btn btn-ghost btn-small';
  edit.textContent = 'Edit';
  edit.addEventListener('click', () => startEdit(task));
  const remove = document.createElement('button');
  remove.type = 'button';
  remove.className = 'btn btn-danger btn-small';
  remove.textContent = 'Delete';
  remove.addEventListener('click', () => {
    state.deletingId = task.id;
    $('#delete-text').textContent = `“${task.title}” will be permanently deleted.`;
    $('#delete-dialog').showModal();
  });
  actions.append(edit, remove);

  card.append(toggle, body, actions);
  return card;
}

async function loadTasks() {
  $('#list-error').textContent = '';
  try {
    const data = await client.get('/api/tasks', { query: queryParams() });
    state.total = data.pagination.total;
    state.pages = Math.max(1, data.pagination.pages);
    state.page = data.pagination.page;
    const list = $('#task-list');
    list.replaceChildren(...data.tasks.map(taskCard));
    $('#empty-state').hidden = data.tasks.length > 0;
    $('#page-info').textContent =
      state.total === 0
        ? 'No tasks'
        : `Page ${state.page} of ${state.pages} · ${state.total} task${state.total === 1 ? '' : 's'}`;
    $('#page-prev').disabled = !data.pagination.has_previous;
    $('#page-next').disabled = !data.pagination.has_next;
  } catch (error) {
    if (error?.status === 401) return; // auth state handler shows login
    $('#list-error').textContent = errorMessage(error, 'Could not load tasks.');
  }
}

async function refresh() {
  await Promise.all([loadTasks(), loadStats()]);
}

let searchTimer = null;
$('#search').addEventListener('input', () => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    state.page = 1;
    loadTasks();
  }, 300);
});
for (const id of ['#filter-status', '#filter-priority', '#sort']) {
  $(id).addEventListener('change', () => {
    state.page = 1;
    loadTasks();
  });
}
$('#page-prev').addEventListener('click', () => {
  if (state.page > 1) {
    state.page -= 1;
    loadTasks();
  }
});
$('#page-next').addEventListener('click', () => {
  if (state.page < state.pages) {
    state.page += 1;
    loadTasks();
  }
});

/* ------------------------------------------------------------- task form */
const taskFormEl = $('#task-form');
const taskForm = createForm({
  initialValues: { title: '', description: '', status: 'todo', priority: 'medium', due_date: '' },
  onSubmit: async (values) => {
    const payload = { ...values, due_date: values.due_date || null };
    if (state.editingId) {
      await client.put(`/api/tasks/${state.editingId}`, payload);
      toast('Task updated');
    } else {
      await client.post('/api/tasks', payload);
      toast('Task created');
      state.page = 1;
    }
    stopEdit();
    await refresh();
  },
});
taskFormEl.addEventListener('input', (event) => taskForm.handleChange(event));
taskFormEl.addEventListener('change', (event) => taskForm.handleChange(event));
taskFormEl.addEventListener('submit', async (event) => {
  $('#task-error').textContent = '';
  const submit = $('#task-submit');
  submit.disabled = true;
  try {
    await taskForm.submit(event);
    showFieldErrors(taskFormEl, taskForm.errors);
    if (taskForm.submitError) {
      $('#task-error').textContent = errorMessage(taskForm.submitError, 'Could not save the task.');
    }
  } finally {
    submit.disabled = false;
  }
});

function startEdit(task) {
  state.editingId = task.id;
  const values = {
    title: task.title,
    description: task.description ?? '',
    status: task.status,
    priority: task.priority,
    due_date: task.due_date ?? '',
  };
  taskForm.reset(values);
  for (const [name, value] of Object.entries(values)) {
    const input = taskFormEl.elements.namedItem(name);
    if (input) input.value = value;
  }
  $('#task-form-title').textContent = 'Edit task';
  $('#task-submit').textContent = 'Save changes';
  $('#task-cancel').hidden = false;
  taskFormEl.scrollIntoView({ behavior: 'smooth', block: 'start' });
  taskFormEl.elements.namedItem('title')?.focus();
}

function stopEdit() {
  state.editingId = null;
  taskForm.reset();
  taskFormEl.reset();
  taskFormEl.elements.namedItem('status').value = 'todo';
  taskFormEl.elements.namedItem('priority').value = 'medium';
  $('#task-form-title').textContent = 'New task';
  $('#task-submit').textContent = 'Add task';
  $('#task-cancel').hidden = true;
  showFieldErrors(taskFormEl, {});
}
$('#task-cancel').addEventListener('click', stopEdit);

/* ---------------------------------------------------------------- delete */
$('#delete-cancel').addEventListener('click', () => $('#delete-dialog').close());
$('#delete-confirm').addEventListener('click', async () => {
  const id = state.deletingId;
  $('#delete-dialog').close();
  if (!id) return;
  try {
    await client.delete(`/api/tasks/${id}`);
    toast('Task deleted');
    if (state.editingId === id) stopEdit();
    await refresh();
  } catch (error) {
    $('#list-error').textContent = errorMessage(error, 'Could not delete the task.');
  } finally {
    state.deletingId = null;
  }
});

/* --------------------------------------------------------------- session */
function renderSession(authState) {
  const session = $('#session');
  session.replaceChildren();
  $('#auth-view').hidden = authState.isAuthenticated;
  $('#app-view').hidden = !authState.isAuthenticated;
  if (authState.isAuthenticated && authState.user) {
    const user = authState.user;
    $('#greeting').textContent = `My tasks`;
    const wrap = document.createElement('div');
    wrap.className = 'session-user';
    const avatar = document.createElement('span');
    avatar.className = 'avatar';
    avatar.textContent = (user.name || user.email || '?').trim().charAt(0).toUpperCase();
    const text = document.createElement('span');
    const name = document.createElement('span');
    name.className = 'session-name';
    name.textContent = user.name || 'Spanstack user';
    const email = document.createElement('span');
    email.className = 'session-email';
    email.textContent = user.email || '';
    text.append(name, document.createElement('br'), email);
    wrap.append(avatar, text);
    const logout = document.createElement('button');
    logout.type = 'button';
    logout.className = 'btn btn-ghost btn-small';
    logout.textContent = 'Log out';
    logout.addEventListener('click', async () => {
      await auth.logout();
      stopEdit();
      toast('Logged out');
    });
    session.append(wrap, logout);
    refresh();
  }
}
auth.subscribe(renderSession);
setAuthMode('login');
auth.init();
