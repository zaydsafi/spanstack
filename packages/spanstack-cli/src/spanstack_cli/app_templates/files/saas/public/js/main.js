// __APP_TITLE__ frontend — vanilla JS on the Spanstack SDK shell
// (shared.js).  Views: Dashboard, Workspaces (members/invites),
// Billing (mock checkout), Settings.
import { api, boot, errorText, esc, refreshBell, setNav, toast } from '/shared.js';

const app = document.getElementById('app');
let profile = null;
let workspaces = [];
let currentId = localStorage.getItem('saas-workspace') || '';
let view = 'dashboard';

const current = () => workspaces.find((w) => w.id === currentId) || workspaces[0] || null;
const isManager = (ws) => ws && (ws.my_role === 'owner' || ws.my_role === 'admin');
const when = (iso) => new Date(iso).toLocaleString();

function nav() {
  setNav([
    { id: 'dashboard', label: 'Dashboard' },
    { id: 'workspaces', label: 'Workspaces' },
    { id: 'billing', label: 'Billing' },
    { id: 'settings', label: 'Settings' },
  ], view, (id) => { view = id; render(); });
}

async function loadWorkspaces() {
  // Join workspaces that invited this email before the account existed.
  try {
    const { accepted } = await api.post('/api/invites/accept-check', {});
    accepted.forEach((a) => toast(`You joined ${a.workspace_name} as ${a.role}`));
  } catch { /* non-fatal */ }
  const data = await api.get('/api/workspaces');
  workspaces = data.workspaces;
  if (!current() && workspaces.length) currentId = workspaces[0].id;
  if (current()) {
    currentId = current().id;
    localStorage.setItem('saas-workspace', currentId);
  }
}

function workspacePicker() {
  if (!workspaces.length) return '';
  return `<label class="field" style="max-width:320px"><span>Workspace</span>
    <select id="ws-picker">${workspaces.map((w) => `
      <option value="${esc(w.id)}" ${w.id === currentId ? 'selected' : ''}>
        ${esc(w.name)} (${esc(w.my_role)})</option>`).join('')}</select></label>`;
}

function bindPicker() {
  const picker = document.getElementById('ws-picker');
  if (picker) picker.addEventListener('change', () => {
    currentId = picker.value;
    localStorage.setItem('saas-workspace', currentId);
    render();
  });
}

function activityList(activity) {
  if (!activity.length) return '<p class="muted">No activity yet.</p>';
  return activity.map((a) => `
    <div class="row spread" style="border-bottom:1px solid var(--border);padding:.5rem 0">
      <span>${esc(a.message)}</span>
      <small class="muted">${esc(when(a.created_at))}</small>
    </div>`).join('');
}

async function renderDashboard() {
  const ws = current();
  if (!ws) {
    app.innerHTML = `<section class="card"><h2>Welcome, ${esc(profile.display_name)}</h2>
      <p class="muted">You are not in a workspace yet. Create your first one to get started.</p>
      ${createWorkspaceForm()}</section>`;
    bindCreateWorkspace();
    return;
  }
  const data = await api.get(`/api/workspaces/${ws.id}/dashboard`);
  const s = data.stats;
  const usage = s.member_limit ? Math.min(100, Math.round((s.members / s.member_limit) * 100)) : 0;
  app.innerHTML = `
    <div class="row spread"><h2>${esc(ws.name)}</h2><span class="badge">${esc(ws.my_role)}</span></div>
    ${workspacePicker()}
    ${ws.description ? `<p class="muted">${esc(ws.description)}</p>` : ''}
    <div class="grid">
      <article class="card"><div class="muted">Members</div><div class="stat">${s.members}</div>
        ${s.member_limit ? `<div class="progress"><div style="width:${usage}%"></div></div>
        <small class="muted">${s.members} of ${s.member_limit} seats on ${esc(s.plan_name)}</small>`
        : `<small class="muted">Unlimited seats on ${esc(s.plan_name)}</small>`}</article>
      <article class="card"><div class="muted">Plan</div><div class="stat">${esc(s.plan_name)}</div>
        <span class="badge ${s.subscription_status === 'active' ? 'badge-ok' : 'badge-warn'}">
          ${esc(s.subscription_status)}</span></article>
      <article class="card"><div class="muted">Activity</div><div class="stat">${s.activity_count}</div>
        <small class="muted">events recorded</small></article>
      <article class="card"><div class="muted">Pending invites</div>
        <div class="stat">${s.pending_invites}</div>
        <small class="muted">waiting to register</small></article>
    </div>
    <section class="card"><h3>Recent activity</h3>${activityList(data.recent_activity)}</section>`;
  bindPicker();
}

function createWorkspaceForm() {
  return `<form id="create-ws">
    <label class="field"><span>Workspace name</span>
      <input name="name" required maxlength="80" placeholder="Acme Inc." /></label>
    <label class="field"><span>Description (optional)</span>
      <input name="description" maxlength="300" placeholder="What does this team do?" /></label>
    <button class="btn" type="submit">Create workspace</button></form>`;
}

function bindCreateWorkspace() {
  const form = document.getElementById('create-ws');
  if (!form) return;
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(form).entries());
    try {
      const { workspace } = await api.post('/api/workspaces', payload);
      currentId = workspace.id;
      toast(`Workspace "${workspace.name}" created`);
      await loadWorkspaces();
      view = 'dashboard';
      render();
    } catch (e) { toast(errorText(e), true); }
  });
}

async function renderWorkspaces() {
  const ws = current();
  let membersHtml = '<p class="muted">Create or join a workspace first.</p>';
  if (ws) {
    const data = await api.get(`/api/workspaces/${ws.id}/members`);
    const manager = isManager(ws);
    membersHtml = `
      <div class="row spread"><h3>${esc(ws.name)} members</h3>
        <span class="badge">${esc(ws.my_role)}</span></div>
      <table><thead><tr><th>Name</th><th>Email</th><th>Role</th><th>Joined</th>
        ${manager ? '<th>Actions</th>' : ''}</tr></thead>
      <tbody>${data.members.map((m) => `<tr>
        <td>${esc(m.name)}${m.user_id === profile.user_id ? ' (you)' : ''}</td>
        <td class="muted">${esc(m.email)}</td>
        <td><span class="badge">${esc(m.role)}</span></td>
        <td class="muted">${esc(new Date(m.joined_at).toLocaleDateString())}</td>
        ${manager ? `<td><div class="row">
          ${m.role !== 'owner' && m.user_id !== profile.user_id ? `
            <select data-role-for="${m.user_id}" aria-label="Role for ${esc(m.name)}">
              <option value="member" ${m.role === 'member' ? 'selected' : ''}>member</option>
              <option value="admin" ${m.role === 'admin' ? 'selected' : ''}>admin</option>
            </select>
            <button class="btn btn-ghost btn-small" data-remove="${m.user_id}">Remove</button>`
          : '<span class="muted">—</span>'}
        </div></td>` : ''}
      </tr>`).join('')}</tbody></table>
      ${data.pending_invites.length ? `<h4>Pending invites</h4>
        ${data.pending_invites.map((i) => `<div class="row spread">
          <span>${esc(i.email)} <span class="badge badge-warn">${esc(i.role)}</span></span>
          <button class="btn btn-ghost btn-small" data-revoke="${esc(i.id)}">Revoke</button>
        </div>`).join('')}` : ''}
      ${manager ? `<h4>Invite by email</h4>
        <form id="invite-form" class="row">
          <input name="email" type="email" required placeholder="teammate@example.com"
            style="flex:2;min-width:200px" />
          <select name="role"><option value="member">member</option>
            <option value="admin">admin</option></select>
          <button class="btn" type="submit">Invite</button>
        </form>
        <p class="muted">Existing users are added immediately; new emails get a pending
          invite that is accepted automatically when they register and sign in.</p>` : ''}
      <div class="row" style="margin-top:1rem">
        ${ws.my_role !== 'owner'
          ? '<button id="leave" class="btn btn-ghost">Leave workspace</button>' : ''}
        ${ws.my_role === 'owner'
          ? '<button id="delete-ws" class="btn btn-danger">Delete workspace</button>' : ''}
      </div>`;
  }
  app.innerHTML = `
    <h2>Workspaces</h2>
    <div class="grid">${workspaces.map((w) => `
      <article class="card">
        <div class="row spread"><strong>${esc(w.name)}</strong>
          <span class="badge">${esc(w.my_role)}</span></div>
        <p class="muted">${esc(w.description || 'No description')}</p>
        <p class="muted">${w.member_count} member(s) · ${esc(w.plan_name)} plan</p>
        <button class="btn btn-ghost btn-small" data-open="${esc(w.id)}">
          ${w.id === currentId ? 'Selected' : 'Open'}</button>
      </article>`).join('') || '<p class="muted">No workspaces yet.</p>'}
    </div>
    <section class="card">${membersHtml}</section>
    <section class="card"><h3>New workspace</h3>${createWorkspaceForm()}</section>`;
  bindCreateWorkspace();
  app.querySelectorAll('[data-open]').forEach((btn) => btn.addEventListener('click', () => {
    currentId = btn.dataset.open;
    localStorage.setItem('saas-workspace', currentId);
    render();
  }));
  if (!ws) return;
  app.querySelectorAll('[data-role-for]').forEach((select) => {
    select.addEventListener('change', async () => {
      try {
        await api.patch(`/api/workspaces/${ws.id}/members/${select.dataset.roleFor}`,
          { role: select.value });
        toast('Role updated');
        refreshBell();
        render();
      } catch (e) { toast(errorText(e), true); render(); }
    });
  });
  app.querySelectorAll('[data-remove]').forEach((btn) => btn.addEventListener('click', async () => {
    if (!confirm('Remove this member from the workspace?')) return;
    try {
      await api.delete(`/api/workspaces/${ws.id}/members/${btn.dataset.remove}`);
      toast('Member removed');
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); }
  }));
  app.querySelectorAll('[data-revoke]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      await api.delete(`/api/workspaces/${ws.id}/invites/${btn.dataset.revoke}`);
      toast('Invite revoked');
      render();
    } catch (e) { toast(errorText(e), true); }
  }));
  const inviteForm = document.getElementById('invite-form');
  if (inviteForm) inviteForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(inviteForm).entries());
    try {
      const result = await api.post(`/api/workspaces/${ws.id}/invites`, payload);
      toast(result.status === 'added'
        ? `${result.email} added as ${result.role}`
        : `Invite pending for ${result.email} — they will join when they register`);
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); }
  });
  const leave = document.getElementById('leave');
  if (leave) leave.addEventListener('click', async () => {
    if (!confirm(`Leave ${ws.name}?`)) return;
    try {
      await api.post(`/api/workspaces/${ws.id}/leave`, {});
      toast('You left the workspace');
      currentId = '';
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); }
  });
  const del = document.getElementById('delete-ws');
  if (del) del.addEventListener('click', async () => {
    if (!confirm(`Delete ${ws.name} for everyone? This cannot be undone.`)) return;
    try {
      await api.delete(`/api/workspaces/${ws.id}`);
      toast('Workspace deleted');
      currentId = '';
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); }
  });
}

async function renderBilling() {
  const ws = current();
  if (!ws) {
    app.innerHTML = '<section class="card"><h2>Billing</h2>' +
      '<p class="muted">Create a workspace first.</p></section>';
    return;
  }
  const [{ plans }, billing] = await Promise.all([
    api.get('/api/billing/plans'),
    api.get(`/api/workspaces/${ws.id}/billing`),
  ]);
  const sub = billing.subscription;
  const manager = isManager(ws);
  app.innerHTML = `
    <h2>Billing — ${esc(ws.name)}</h2>
    ${workspacePicker()}
    <section class="card">
      <div class="row spread"><strong>Current plan: ${esc(billing.plan.name)}</strong>
        <span class="badge ${sub.status === 'active' ? 'badge-ok' : 'badge-warn'}">
          ${esc(sub.status)}</span></div>
      <p class="muted">Mock billing via spanstack-payments FakeGateway — checkout is
        simulated locally and <strong>no card is ever charged</strong>.
        ${sub.current_period_end
          ? `Current period ends ${esc(new Date(sub.current_period_end).toLocaleDateString())}.`
          : ''}</p>
      ${manager && sub.plan_id !== 'free' && sub.status !== 'canceled'
        ? '<button id="cancel-sub" class="btn btn-ghost">Cancel subscription</button>' : ''}
      ${manager ? '' : '<p class="muted">Only owners and admins can change billing.</p>'}
    </section>
    <div class="grid">${plans.map((plan) => `
      <article class="card">
        <div class="row spread"><h3>${esc(plan.name)}</h3>
          ${plan.id === sub.plan_id ? '<span class="badge badge-ok">current</span>' : ''}</div>
        <p><span class="price">${esc(plan.price_formatted)}</span>
          <span class="muted">/ ${esc(plan.interval)}</span></p>
        <ul>${plan.features.map((f) => `<li>${esc(f)}</li>`).join('')}</ul>
        <button class="btn" data-checkout="${esc(plan.id)}"
          ${!manager || plan.id === sub.plan_id ? 'disabled' : ''}>
          ${plan.id === sub.plan_id ? 'Current plan' : `Switch to ${esc(plan.name)} (mock)`}
        </button>
      </article>`).join('')}
    </div>`;
  bindPicker();
  app.querySelectorAll('[data-checkout]').forEach((btn) => btn.addEventListener('click', async () => {
    btn.disabled = true;
    try {
      const result = await api.post(`/api/workspaces/${ws.id}/billing/checkout`,
        { plan_id: btn.dataset.checkout });
      toast(`Mock checkout complete (${result.checkout.payment_status}) — ` +
        `now on ${result.plan.name}. No charge was made.`);
      refreshBell();
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); btn.disabled = false; }
  }));
  const cancel = document.getElementById('cancel-sub');
  if (cancel) cancel.addEventListener('click', async () => {
    if (!confirm('Cancel the subscription and return to the Free plan?')) return;
    try {
      await api.post(`/api/workspaces/${ws.id}/billing/cancel`, {});
      toast('Subscription canceled (mock) — back on Free');
      refreshBell();
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); }
  });
}

async function renderSettings() {
  const ws = current();
  app.innerHTML = `
    <h2>Settings</h2>
    <section class="card"><h3>Your profile</h3>
      <form id="profile-form">
        <label class="field"><span>Display name</span>
          <input name="display_name" required maxlength="80"
            value="${esc(profile.display_name)}" /></label>
        <label class="field"><span>Bio</span>
          <input name="bio" maxlength="300" value="${esc(profile.bio || '')}" /></label>
        <p class="muted">${esc(profile.email)} · account role
          <span class="badge">${esc(profile.role)}</span></p>
        <button class="btn" type="submit">Save profile</button>
      </form></section>
    ${ws ? `<section class="card"><h3>Workspace settings — ${esc(ws.name)}</h3>
      ${workspacePicker()}
      ${isManager(ws) ? `<form id="ws-settings">
        <label class="field"><span>Name</span>
          <input name="name" required maxlength="80" value="${esc(ws.name)}" /></label>
        <label class="field"><span>Description</span>
          <input name="description" maxlength="300" value="${esc(ws.description)}" /></label>
        <button class="btn" type="submit">Save workspace</button>
      </form>` : '<p class="muted">Only owners and admins can change workspace settings.</p>'}
    </section>` : ''}`;
  bindPicker();
  document.getElementById('profile-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.target).entries());
    try {
      const data = await api.patch('/api/me', payload);
      profile = data.profile;
      toast('Profile saved');
    } catch (e) { toast(errorText(e), true); }
  });
  const wsForm = document.getElementById('ws-settings');
  if (wsForm) wsForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(wsForm).entries());
    try {
      await api.patch(`/api/workspaces/${ws.id}`, payload);
      toast('Workspace settings saved');
      await loadWorkspaces();
      render();
    } catch (e) { toast(errorText(e), true); }
  });
}

async function render() {
  nav();
  app.innerHTML = '<p class="muted">Loading…</p>';
  try {
    if (view === 'dashboard') await renderDashboard();
    else if (view === 'workspaces') await renderWorkspaces();
    else if (view === 'billing') await renderBilling();
    else await renderSettings();
  } catch (e) {
    app.innerHTML = `<section class="card"><p>${esc(errorText(e))}</p></section>`;
  }
}

boot({
  hero: `<h1>Your team, <span class="gradient-text">one workspace</span></h1>
    <p class="muted">Multi-workspace SaaS starter: teams with owner/admin/member roles,
    email invites, dashboard stats, activity feed and mock billing — built entirely
    with Spanstack.</p>
    <p class="muted">Demo: <code>SPANSTACK_SEED_DEMO=1 python3 run.py</code>, then sign in
    as <code>owner@demo.local</code> / <code>demo-password-123</code>.</p>`,
  render: async (me) => {
    profile = me;
    await loadWorkspaces();
    await render();
  },
});
