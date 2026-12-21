// Spanstack CMS admin — vanilla JS, no build step, real @spanstack SDKs.
import { createClient, localStorageTokenStore } from '/sdk/client/src/index.js';
import { createAuth } from '/sdk/auth/src/index.js';

const client = createClient({ baseUrl: '', tokenStore: localStorageTokenStore() });
const auth = createAuth(client);
const $ = (s) => document.querySelector(s);
const esc = (v) => String(v ?? '').replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const RANK = { subscriber: 1, author: 2, editor: 3, admin: 4 };
let me = null;
let toastTimer = null;

function toast(msg) {
  const el = $('#toast'); el.textContent = msg; el.hidden = false;
  clearTimeout(toastTimer); toastTimer = setTimeout(() => { el.hidden = true; }, 3400);
}
function fail(err, fallback = 'Something went wrong') {
  const errors = err?.errors ? Object.values(err.errors).flat().join(' ') : '';
  toast(errors || err?.message || fallback);
}
const myRank = () => Math.max(0, ...(me?.roles ?? []).map((r) => RANK[r] ?? 0));
const view = () => $('#view');
function setTitle(t) { $('#view-title').textContent = t; }

/* ------------------------------------------------------------------ auth */
let authMode = 'login';
function setAuthMode(mode) {
  authMode = mode;
  $('#tab-login').classList.toggle('is-active', mode === 'login');
  $('#tab-register').classList.toggle('is-active', mode === 'register');
  $('#name-field').hidden = mode === 'login';
  $('#auth-title').textContent = mode === 'login' ? 'Welcome back' : 'Create your account';
  $('#auth-submit').textContent = mode === 'register' ? 'Create account' : 'Log in';
}
$('#tab-login').addEventListener('click', () => setAuthMode('login'));
$('#tab-register').addEventListener('click', () => setAuthMode('register'));
$('#auth-form').addEventListener('submit', async (e) => {
  e.preventDefault();
  $('#auth-error').textContent = '';
  const data = Object.fromEntries(new FormData(e.target));
  const btn = $('#auth-submit'); btn.disabled = true;
  try {
    if (authMode === 'register') await auth.register(data);
    else await auth.login({ email: data.email, password: data.password });
    await enterApp();
  } catch (err) {
    $('#auth-error').textContent = err?.message ?? 'Authentication failed';
  } finally { btn.disabled = false; }
});
$('#logout').addEventListener('click', async () => {
  await auth.logout().catch(() => {});
  me = null; $('#app-view').hidden = true; $('#auth-view').hidden = false;
});
$('#menu-toggle').addEventListener('click', () =>
  document.querySelector('.sidebar').classList.toggle('open'));
$('#new-post-btn').addEventListener('click', () => postEditor());

const NAV = [
  ['dashboard', 'Dashboard', 2], ['posts', 'Posts', 2], ['pages', 'Pages', 3],
  ['categories', 'Categories', 2], ['tags', 'Tags', 2], ['media', 'Media', 2],
  ['comments', 'Comments', 3], ['users', 'Users', 4], ['menus', 'Menus', 3],
  ['settings', 'Settings', 4], ['activity', 'Activity log', 3],
];
const VIEWS = {};
function renderNav(active) {
  $('#side-nav').innerHTML = NAV.filter(([, , min]) => myRank() >= min)
    .map(([key, label]) =>
      `<button data-view="${key}" class="${key === active ? 'is-active' : ''}">${label}</button>`)
    .join('');
  for (const btn of document.querySelectorAll('#side-nav button')) {
    btn.addEventListener('click', () => {
      document.querySelector('.sidebar').classList.remove('open');
      VIEWS[btn.dataset.view]();
    });
  }
}
async function enterApp() {
  const data = await client.get('/api/auth/me');
  me = data.user;
  if (myRank() < 2) {
    $('#auth-error').textContent =
      'Your account is a subscriber. Ask an admin to promote you to author.';
    await auth.logout().catch(() => {});
    return;
  }
  $('#who-name').textContent = me.name;
  $('#who-role').textContent = me.roles.join(', ');
  $('#auth-view').hidden = true;
  $('#app-view').hidden = false;
  await VIEWS.dashboard();
}

/* ------------------------------------------------------------- dashboard */
VIEWS.dashboard = async () => {
  setTitle('Dashboard'); renderNav('dashboard');
  const d = await client.get('/api/admin/dashboard');
  const s = d.stats;
  const max = Math.max(1, ...d.chart.map((c) => c.posts));
  view().innerHTML = `
    <div class="grid">
      ${[['Posts', s.posts], ['Published', s.published], ['Drafts', s.drafts],
         ['Pages', s.pages], ['Comments', s.comments], ['Pending comments', s.pending_comments],
         ['Users', s.users], ['Media', s.media], ['Categories', s.categories], ['Tags', s.tags]]
        .map(([label, n]) => `<div class="stat"><b>${n}</b><span>${label}</span></div>`).join('')}
    </div>
    <div class="card"><h3>Posts created — last 14 days</h3>
      <div class="bars">${d.chart.map((c) =>
        `<div title="${c.date}: ${c.posts}" style="height:${Math.max(3, c.posts / max * 100)}%"></div>`).join('')}
      </div></div>
    <div class="card"><h3>Recent posts</h3>${postTable(d.recent_posts)}</div>
    <div class="card"><h3>Recent activity</h3>
      ${d.recent_activity.map((a) =>
        `<p class="muted">${esc(a.created_at?.slice(0, 16).replace('T', ' '))} —
         <strong>${esc(a.action)}</strong> ${esc(a.detail)}</p>`).join('') || '<p class="muted">No activity yet.</p>'}
    </div>`;
  bindPostActions();
};

function postTable(posts) {
  if (!posts.length) return '<p class="muted">No posts yet.</p>';
  return `<table><thead><tr><th>Title</th><th>Status</th><th>Category</th><th>Author</th><th></th></tr></thead>
  <tbody>${posts.map((p) => `<tr>
    <td><strong>${esc(p.title)}</strong><br><span class="muted small">/${esc(p.slug)}</span></td>
    <td><span class="status ${esc(p.status)}">${esc(p.status)}</span></td>
    <td>${esc(p.category?.name ?? '—')}</td><td>${esc(p.author?.name ?? '—')}</td>
    <td><div class="row-actions">
      <button data-edit-post="${p.id}">Edit</button>
      ${p.status === 'published'
        ? `<button data-unpublish="${p.id}">Unpublish</button><a href="${esc(p.url)}" target="_blank" rel="noopener"><button>View</button></a>`
        : `<button data-publish="${p.id}">Publish</button>`}
      <button class="danger" data-delete-post="${p.id}">Delete</button>
    </div></td></tr>`).join('')}</tbody></table>`;
}
function bindPostActions(refresh = () => VIEWS.posts()) {
  view().querySelectorAll('[data-edit-post]').forEach((b) =>
    b.addEventListener('click', () => postEditor(Number(b.dataset.editPost))));
  view().querySelectorAll('[data-publish]').forEach((b) =>
    b.addEventListener('click', async () => {
      await client.post(`/api/admin/posts/${b.dataset.publish}/publish`, {});
      toast('Post published'); refresh();
    }));
  view().querySelectorAll('[data-unpublish]').forEach((b) =>
    b.addEventListener('click', async () => {
      await client.post(`/api/admin/posts/${b.dataset.unpublish}/unpublish`, {});
      toast('Post unpublished'); refresh();
    }));
  view().querySelectorAll('[data-delete-post]').forEach((b) =>
    b.addEventListener('click', async () => {
      if (!confirm('Delete this post permanently?')) return;
      await client.delete(`/api/admin/posts/${b.dataset.deletePost}`);
      toast('Post deleted'); refresh();
    }));
}

/* ----------------------------------------------------------------- posts */
VIEWS.posts = async () => {
  setTitle('Posts'); renderNav('posts');
  view().innerHTML = `
    <div class="toolbar">
      <input id="post-search" placeholder="Search posts…">
      <select id="post-status"><option value="">All statuses</option>
        ${['draft', 'published', 'scheduled', 'archived'].map((s) => `<option>${s}</option>`).join('')}
      </select>
      <button class="primary" id="add-post">+ New post</button>
    </div><div class="card" id="post-list">Loading…</div>`;
  const load = async () => {
    const q = new URLSearchParams({ per_page: 50 });
    if ($('#post-search').value) q.set('search', $('#post-search').value);
    if ($('#post-status').value) q.set('status', $('#post-status').value);
    const d = await client.get(`/api/admin/posts?${q}`);
    $('#post-list').innerHTML = postTable(d.posts);
    bindPostActions(load);
  };
  $('#add-post').addEventListener('click', () => postEditor());
  $('#post-search').addEventListener('input', load);
  $('#post-status').addEventListener('change', load);
  await load();
};

async function postEditor(id = null) {
  setTitle(id ? 'Edit post' : 'New post'); renderNav('posts');
  const [cats, tags, existing] = await Promise.all([
    client.get('/api/admin/categories'), client.get('/api/admin/tags'),
    id ? client.get(`/api/admin/posts/${id}`) : Promise.resolve(null),
  ]);
  const p = existing?.post ?? { title: '', slug: '', excerpt: '', body: '', status: 'draft',
    featured_image: '', seo_title: '', seo_description: '', category_id: null, tags: [],
    publish_at: null };
  const chosen = new Set(p.tags.map((t) => t.id));
  view().innerHTML = `
  <form id="post-form" class="card">
    <label>Title<input name="title" required maxlength="240" value="${esc(p.title)}"></label>
    <div class="form-grid">
      <label>Slug (blank = auto)<input name="slug" value="${esc(p.slug)}"></label>
      <label>Status<select name="status">
        ${['draft', 'published', 'scheduled', 'archived'].map((s) =>
          `<option ${s === p.status ? 'selected' : ''}>${s}</option>`).join('')}</select></label>
      <label>Category<select name="category_id"><option value="">— none —</option>
        ${cats.categories.map((c) =>
          `<option value="${c.id}" ${c.id === p.category_id ? 'selected' : ''}>${esc(c.name)}</option>`).join('')}
        </select></label>
      <label>Publish at (for scheduled)<input name="publish_at" type="datetime-local"
        value="${esc(p.publish_at?.slice(0, 16) ?? '')}"></label>
      <label>Featured image URL<input name="featured_image" value="${esc(p.featured_image)}"
        placeholder="/media/… (pick from Media library)"></label>
      <label>Excerpt<textarea name="excerpt" rows="2">${esc(p.excerpt)}</textarea></label>
    </div>
    <label>Tags</label>
    <div class="checks">${tags.tags.map((t) =>
      `<label><input type="checkbox" name="tag_ids" value="${t.id}"
        ${chosen.has(t.id) ? 'checked' : ''}> ${esc(t.name)}</label>`).join('') ||
      '<span class="muted">No tags yet — create some under Tags.</span>'}</div>
    <div class="editor-grid">
      <label>Body (Markdown)<textarea name="body" rows="18">${esc(p.body)}</textarea></label>
      <div><label>Preview</label><div class="preview" id="md-preview"></div></div>
    </div>
    <div class="form-grid">
      <label>SEO title<input name="seo_title" value="${esc(p.seo_title)}"></label>
      <label>SEO description<input name="seo_description" value="${esc(p.seo_description)}"></label>
    </div>
    <div class="row-actions">
      <button class="primary" type="submit">Save post</button>
      <button type="button" id="cancel-post">Cancel</button>
    </div>
  </form>`;
  const bodyEl = view().querySelector('[name=body]');
  const preview = async () => {
    const d = await client.post('/api/admin/preview', { body: bodyEl.value });
    $('#md-preview').innerHTML = d.html || '<p class="muted">Nothing to preview.</p>';
  };
  let timer; bodyEl.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(preview, 350); });
  await preview();
  $('#cancel-post').addEventListener('click', () => VIEWS.posts());
  $('#post-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const payload = {
      title: f.get('title'), slug: f.get('slug'), status: f.get('status'),
      category_id: f.get('category_id') ? Number(f.get('category_id')) : null,
      publish_at: f.get('publish_at') || null, featured_image: f.get('featured_image'),
      excerpt: f.get('excerpt'), body: f.get('body'), seo_title: f.get('seo_title'),
      seo_description: f.get('seo_description'),
      tag_ids: f.getAll('tag_ids').map(Number),
    };
    try {
      if (id) await client.put(`/api/admin/posts/${id}`, payload);
      else await client.post('/api/admin/posts', payload);
      toast('Post saved'); VIEWS.posts();
    } catch (err) { fail(err, 'Could not save post'); }
  });
}

/* ----------------------------------------------------------------- pages */
VIEWS.pages = async () => {
  setTitle('Pages'); renderNav('pages');
  const d = await client.get('/api/admin/pages?per_page=50');
  view().innerHTML = `
    <div class="toolbar"><button class="primary" id="add-page">+ New page</button></div>
    <div class="card">${d.pages.length ? `<table><thead><tr><th>Title</th><th>Status</th><th>URL</th><th></th></tr></thead>
      <tbody>${d.pages.map((p) => `<tr><td><strong>${esc(p.title)}</strong></td>
        <td><span class="status ${esc(p.status)}">${esc(p.status)}</span></td>
        <td><a href="${esc(p.url)}" target="_blank" rel="noopener">${esc(p.url)}</a></td>
        <td><div class="row-actions"><button data-edit-page="${p.id}">Edit</button>
        <button class="danger" data-delete-page="${p.id}">Delete</button></div></td></tr>`).join('')}
      </tbody></table>` : '<p class="muted">No pages yet.</p>'}</div>`;
  $('#add-page').addEventListener('click', () => pageEditor());
  view().querySelectorAll('[data-edit-page]').forEach((b) =>
    b.addEventListener('click', () => pageEditor(Number(b.dataset.editPage))));
  view().querySelectorAll('[data-delete-page]').forEach((b) =>
    b.addEventListener('click', async () => {
      if (!confirm('Delete this page?')) return;
      await client.delete(`/api/admin/pages/${b.dataset.deletePage}`);
      toast('Page deleted'); VIEWS.pages();
    }));
};
async function pageEditor(id = null) {
  setTitle(id ? 'Edit page' : 'New page'); renderNav('pages');
  const existing = id ? await client.get(`/api/admin/pages/${id}`) : null;
  const p = existing?.page ?? { title: '', slug: '', body: '', status: 'draft',
    seo_title: '', seo_description: '', sort_order: 0 };
  view().innerHTML = `<form id="page-form" class="card">
    <label>Title<input name="title" required value="${esc(p.title)}"></label>
    <div class="form-grid">
      <label>Slug (blank = auto)<input name="slug" value="${esc(p.slug)}"></label>
      <label>Status<select name="status">
        ${['draft', 'published'].map((s) =>
          `<option ${s === p.status ? 'selected' : ''}>${s}</option>`).join('')}</select></label>
      <label>Sort order<input name="sort_order" type="number" value="${p.sort_order}"></label>
      <label>SEO title<input name="seo_title" value="${esc(p.seo_title)}"></label>
    </div>
    <label>SEO description<input name="seo_description" value="${esc(p.seo_description)}"></label>
    <div class="editor-grid">
      <label>Body (Markdown)<textarea name="body" rows="16">${esc(p.body)}</textarea></label>
      <div><label>Preview</label><div class="preview" id="md-preview"></div></div>
    </div>
    <div class="row-actions"><button class="primary" type="submit">Save page</button>
    <button type="button" id="cancel-page">Cancel</button></div></form>`;
  const bodyEl = view().querySelector('[name=body]');
  const preview = async () => {
    const d = await client.post('/api/admin/preview', { body: bodyEl.value });
    $('#md-preview').innerHTML = d.html;
  };
  let timer; bodyEl.addEventListener('input', () => { clearTimeout(timer); timer = setTimeout(preview, 350); });
  await preview();
  $('#cancel-page').addEventListener('click', () => VIEWS.pages());
  $('#page-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    const payload = { title: f.get('title'), slug: f.get('slug'), status: f.get('status'),
      sort_order: Number(f.get('sort_order') || 0), seo_title: f.get('seo_title'),
      seo_description: f.get('seo_description'), body: f.get('body') };
    try {
      if (id) await client.put(`/api/admin/pages/${id}`, payload);
      else await client.post('/api/admin/pages', payload);
      toast('Page saved'); VIEWS.pages();
    } catch (err) { fail(err, 'Could not save page'); }
  });
}

/* ------------------------------------------------------- categories/tags */
function taxonomyView(kind, label) {
  return async () => {
    setTitle(label); renderNav(kind);
    const d = await client.get(`/api/admin/${kind}`);
    const items = d[kind];
    const canEdit = myRank() >= 3;
    view().innerHTML = `
      ${canEdit ? `<form id="tax-form" class="card"><h3>Add ${label.slice(0, -1).toLowerCase()}</h3>
        <div class="form-grid"><label>Name<input name="name" required></label>
        ${kind === 'categories' ? '<label>Description<input name="description"></label>' : ''}
        </div><button class="primary" type="submit">Add</button></form>` : ''}
      <div class="card">${items.length ? `<table><thead><tr><th>Name</th><th>Slug</th><th>Posts</th><th></th></tr></thead>
        <tbody>${items.map((i) => `<tr><td><strong>${esc(i.name)}</strong>
          ${i.description ? `<br><span class="muted small">${esc(i.description)}</span>` : ''}</td>
          <td>${esc(i.slug)}</td><td>${i.post_count}</td>
          <td>${canEdit ? `<div class="row-actions">
            <button data-rename="${i.id}" data-name="${esc(i.name)}">Rename</button>
            <button class="danger" data-delete-tax="${i.id}">Delete</button></div>` : ''}</td></tr>`).join('')}
        </tbody></table>` : '<p class="muted">None yet.</p>'}</div>`;
    $('#tax-form')?.addEventListener('submit', async (e) => {
      e.preventDefault();
      try {
        await client.post(`/api/admin/${kind}`, Object.fromEntries(new FormData(e.target)));
        toast('Added'); VIEWS[kind]();
      } catch (err) { fail(err); }
    });
    view().querySelectorAll('[data-rename]').forEach((b) =>
      b.addEventListener('click', async () => {
        const name = prompt('New name', b.dataset.name);
        if (!name) return;
        await client.put(`/api/admin/${kind}/${b.dataset.rename}`, { name });
        toast('Renamed'); VIEWS[kind]();
      }));
    view().querySelectorAll('[data-delete-tax]').forEach((b) =>
      b.addEventListener('click', async () => {
        if (!confirm('Delete? Posts keep existing without it.')) return;
        await client.delete(`/api/admin/${kind}/${b.dataset.deleteTax}`);
        toast('Deleted'); VIEWS[kind]();
      }));
  };
}
VIEWS.categories = taxonomyView('categories', 'Categories');
VIEWS.tags = taxonomyView('tags', 'Tags');

/* ----------------------------------------------------------------- media */
VIEWS.media = async () => {
  setTitle('Media library'); renderNav('media');
  const d = await client.get('/api/admin/media?per_page=60');
  view().innerHTML = `
    <form id="upload-form" class="card"><h3>Upload</h3>
      <label>File (png/jpg/gif/webp/svg/pdf/txt/md, max 5 MB)
        <input type="file" name="file" required></label>
      <label>Alt text<input name="alt_text"></label>
      <button class="primary" type="submit">Upload</button></form>
    <div class="media-grid">${d.media.map((m) => `
      <div class="media-item">
        ${m.content_type.startsWith('image/')
          ? `<img src="${esc(m.url)}" alt="${esc(m.alt_text)}">`
          : '<div class="muted" style="height:110px;display:grid;place-items:center">File</div>'}
        <p class="small"><strong>${esc(m.original_name)}</strong><br>
        <span class="muted">${esc(m.content_type)} · ${Math.round(m.size / 1024)} KB</span><br>
        <code class="small">${esc(m.url)}</code></p>
        <div class="row-actions">
          <button data-copy="${esc(m.url)}">Copy URL</button>
          ${myRank() >= 3 ? `<button class="danger" data-delete-media="${m.id}">Delete</button>` : ''}
        </div></div>`).join('') || '<p class="muted">No media yet.</p>'}
    </div>`;
  $('#upload-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const file = e.target.file.files[0];
    try {
      await client.upload('/api/admin/media', file,
        { fields: { alt_text: e.target.alt_text.value } });
      toast('Uploaded'); VIEWS.media();
    } catch (err) { fail(err, 'Upload failed'); }
  });
  view().querySelectorAll('[data-copy]').forEach((b) =>
    b.addEventListener('click', async () => {
      await navigator.clipboard?.writeText(b.dataset.copy).catch(() => {});
      toast(`URL: ${b.dataset.copy}`);
    }));
  view().querySelectorAll('[data-delete-media]').forEach((b) =>
    b.addEventListener('click', async () => {
      if (!confirm('Delete this media file?')) return;
      await client.delete(`/api/admin/media/${b.dataset.deleteMedia}`);
      toast('Deleted'); VIEWS.media();
    }));
};

/* -------------------------------------------------------------- comments */
VIEWS.comments = async () => {
  setTitle('Comments'); renderNav('comments');
  view().innerHTML = `<div class="toolbar">
      <select id="comment-status"><option value="">All</option>
      ${['pending', 'approved', 'rejected', 'spam'].map((s) => `<option>${s}</option>`).join('')}
      </select></div><div class="card" id="comment-list">Loading…</div>`;
  const load = async () => {
    const q = new URLSearchParams({ per_page: 50 });
    if ($('#comment-status').value) q.set('status', $('#comment-status').value);
    const d = await client.get(`/api/admin/comments?${q}`);
    $('#comment-list').innerHTML = d.comments.length
      ? `<table><thead><tr><th>Author</th><th>Comment</th><th>Post</th><th>Status</th><th></th></tr></thead>
        <tbody>${d.comments.map((c) => `<tr>
          <td><strong>${esc(c.author_name)}</strong><br><span class="muted small">${esc(c.author_email)}</span></td>
          <td>${esc(c.body)}</td><td>${esc(c.post_title ?? '')}</td>
          <td><span class="status ${esc(c.status)}">${esc(c.status)}</span></td>
          <td><div class="row-actions">
            <button data-comment-action="approve" data-id="${c.id}">Approve</button>
            <button data-comment-action="reject" data-id="${c.id}">Reject</button>
            <button data-comment-action="spam" data-id="${c.id}">Spam</button>
            <button class="danger" data-delete-comment="${c.id}">Delete</button>
          </div></td></tr>`).join('')}</tbody></table>`
      : '<p class="muted">No comments.</p>';
    view().querySelectorAll('[data-comment-action]').forEach((b) =>
      b.addEventListener('click', async () => {
        await client.post(`/api/admin/comments/${b.dataset.id}/${b.dataset.commentAction}`, {});
        toast('Comment updated'); load();
      }));
    view().querySelectorAll('[data-delete-comment]').forEach((b) =>
      b.addEventListener('click', async () => {
        if (!confirm('Delete this comment?')) return;
        await client.delete(`/api/admin/comments/${b.dataset.deleteComment}`);
        toast('Deleted'); load();
      }));
  };
  $('#comment-status').addEventListener('change', load);
  await load();
};

/* ----------------------------------------------------------------- users */
VIEWS.users = async () => {
  setTitle('Users'); renderNav('users');
  const d = await client.get('/api/admin/users?per_page=50');
  view().innerHTML = `<div class="card"><table>
    <thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Active</th><th></th></tr></thead>
    <tbody>${d.users.map((u) => `<tr>
      <td><strong>${esc(u.name)}</strong></td><td>${esc(u.email)}</td>
      <td><select data-role-for="${u.id}">
        ${['admin', 'editor', 'author', 'subscriber'].map((r) =>
          `<option ${r === u.role ? 'selected' : ''}>${r}</option>`).join('')}</select></td>
      <td>${u.is_active ? 'Yes' : 'No'}</td>
      <td><div class="row-actions">
        ${u.is_active
          ? `<button class="danger" data-deactivate="${u.id}">Deactivate</button>`
          : `<button data-activate="${u.id}">Activate</button>`}
      </div></td></tr>`).join('')}</tbody></table></div>`;
  view().querySelectorAll('[data-role-for]').forEach((sel) =>
    sel.addEventListener('change', async () => {
      try {
        await client.put(`/api/admin/users/${sel.dataset.roleFor}/role`, { role: sel.value });
        toast('Role updated');
      } catch (err) { fail(err); VIEWS.users(); }
    }));
  view().querySelectorAll('[data-deactivate]').forEach((b) =>
    b.addEventListener('click', async () => {
      try { await client.post(`/api/admin/users/${b.dataset.deactivate}/deactivate`, {}); }
      catch (err) { fail(err); }
      VIEWS.users();
    }));
  view().querySelectorAll('[data-activate]').forEach((b) =>
    b.addEventListener('click', async () => {
      await client.post(`/api/admin/users/${b.dataset.activate}/activate`, {});
      VIEWS.users();
    }));
};

/* ----------------------------------------------------------------- menus */
VIEWS.menus = async () => {
  setTitle('Menus'); renderNav('menus');
  const d = await client.get('/api/admin/menus');
  view().innerHTML = `
    <form id="menu-form" class="card"><h3>Add menu link</h3>
      <div class="form-grid">
        <label>Label<input name="label" required></label>
        <label>URL<input name="url" required placeholder="/blog"></label>
        <label>Location<select name="location"><option>header</option><option>footer</option></select></label>
        <label>Sort order<input name="sort_order" type="number" value="0"></label>
      </div><button class="primary" type="submit">Add link</button></form>
    <div class="card">${d.menus.length ? `<table>
      <thead><tr><th>Label</th><th>URL</th><th>Location</th><th>Order</th><th></th></tr></thead>
      <tbody>${d.menus.map((m) => `<tr><td><strong>${esc(m.label)}</strong></td>
        <td>${esc(m.url)}</td><td>${esc(m.location)}</td><td>${m.sort_order}</td>
        <td><button class="danger" data-delete-menu="${m.id}">Delete</button></td></tr>`).join('')}
      </tbody></table>` : '<p class="muted">No menu items — defaults are shown.</p>'}</div>`;
  $('#menu-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = Object.fromEntries(new FormData(e.target));
    f.sort_order = Number(f.sort_order || 0);
    try { await client.post('/api/admin/menus', f); toast('Link added'); VIEWS.menus(); }
    catch (err) { fail(err); }
  });
  view().querySelectorAll('[data-delete-menu]').forEach((b) =>
    b.addEventListener('click', async () => {
      await client.delete(`/api/admin/menus/${b.dataset.deleteMenu}`);
      toast('Deleted'); VIEWS.menus();
    }));
};

/* -------------------------------------------------------------- settings */
VIEWS.settings = async () => {
  setTitle('Site settings'); renderNav('settings');
  const d = await client.get('/api/admin/settings');
  const s = d.settings;
  view().innerHTML = `<form id="settings-form" class="card">
    <label>Site title<input name="site_title" required value="${esc(s.site_title)}"></label>
    <label>Tagline<input name="site_tagline" value="${esc(s.site_tagline)}"></label>
    <label>Posts per page<input name="posts_per_page" type="number" min="1" max="100"
      value="${s.posts_per_page}"></label>
    <div class="checks">
      <label><input type="checkbox" name="comments_enabled" ${s.comments_enabled ? 'checked' : ''}>
        Comments enabled</label>
      <label><input type="checkbox" name="registration_enabled" ${s.registration_enabled ? 'checked' : ''}>
        Registration enabled</label>
    </div>
    <button class="primary" type="submit">Save settings</button></form>`;
  $('#settings-form').addEventListener('submit', async (e) => {
    e.preventDefault();
    const f = new FormData(e.target);
    try {
      await client.put('/api/admin/settings', {
        site_title: f.get('site_title'), site_tagline: f.get('site_tagline'),
        posts_per_page: Number(f.get('posts_per_page')),
        comments_enabled: f.has('comments_enabled'),
        registration_enabled: f.has('registration_enabled'),
      });
      toast('Settings saved — public site updated');
    } catch (err) { fail(err); }
  });
};

/* -------------------------------------------------------------- activity */
VIEWS.activity = async () => {
  setTitle('Activity log'); renderNav('activity');
  const d = await client.get('/api/admin/activity?per_page=50');
  view().innerHTML = `<div class="card">${d.activity.length ? `<table>
    <thead><tr><th>When</th><th>Who</th><th>Action</th><th>Detail</th></tr></thead>
    <tbody>${d.activity.map((a) => `<tr>
      <td class="muted">${esc(a.created_at?.slice(0, 16).replace('T', ' '))}</td>
      <td>${esc(a.actor ?? '—')}</td><td><strong>${esc(a.action)}</strong></td>
      <td>${esc(a.detail)}</td></tr>`).join('')}</tbody></table>`
    : '<p class="muted">No activity yet.</p>'}</div>`;
};

/* ------------------------------------------------------------------ boot */
(async () => {
  try {
    await auth.init();
    if (auth.state?.user || auth.user) await enterApp();
  } catch { /* stay on login */ }
})();
