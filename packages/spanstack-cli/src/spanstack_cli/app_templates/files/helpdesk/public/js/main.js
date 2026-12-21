// __APP_TITLE__ frontend — customers track tickets, agents work the queue.
import { api, boot, esc, errorText, refreshBell, setNav, toast } from '/shared.js';

const app = document.getElementById('app');
let profile = null;
let view = 'tickets';
const isAgent = () => profile?.role === 'agent';

const PRIORITIES = ['low', 'normal', 'high', 'urgent'];
const CATEGORIES = ['general', 'billing', 'technical', 'account', 'other'];
const STATUSES = ['new', 'open', 'pending', 'resolved', 'closed'];

function badge(text, kind = '') {
  return `<span class="badge ${kind}">${esc(text)}</span>`;
}

function priorityBadge(priority) {
  const kind = priority === 'urgent' ? 'badge-danger' : priority === 'high' ? 'badge-warn' : '';
  return badge(priority, kind);
}

function statusBadge(status) {
  const kind = status === 'resolved' || status === 'closed' ? 'badge-ok' : status === 'pending' ? 'badge-warn' : '';
  return badge(status, kind);
}

function slaBadge(ticket) {
  if (!ticket.is_open) return badge('SLA closed', 'badge-ok');
  if (ticket.sla.breached) return badge('SLA breached', 'badge-danger');
  return badge(`due ${new Date(ticket.sla.due_at).toLocaleString()}`, 'badge-ok');
}

function ticketRow(ticket) {
  return `<tr>
    <td><button class="btn btn-ghost btn-small" data-ticket="${esc(ticket.id)}">${esc(ticket.id)}</button></td>
    <td>${esc(ticket.subject)}<br><small class="muted">${esc(ticket.category)} · ${esc(ticket.requester.display_name)}</small></td>
    <td>${priorityBadge(ticket.priority)}</td>
    <td>${statusBadge(ticket.status)}</td>
    <td>${ticket.assignee ? esc(ticket.assignee.display_name) : '<span class="muted">unassigned</span>'}</td>
    <td>${slaBadge(ticket)}</td>
    <td>${ticket.rating ? `${ticket.rating}/5` : ''}</td>
  </tr>`;
}

function ticketTable(tickets, emptyText) {
  if (!tickets.length) return `<p class="muted">${esc(emptyText)}</p>`;
  return `<div class="card" style="overflow-x:auto"><table>
    <thead><tr><th>Ticket</th><th>Subject</th><th>Priority</th><th>Status</th>
    <th>Assignee</th><th>SLA</th><th>CSAT</th></tr></thead>
    <tbody>${tickets.map(ticketRow).join('')}</tbody></table></div>`;
}

function bindTicketButtons() {
  app.querySelectorAll('[data-ticket]').forEach((btn) => {
    btn.addEventListener('click', () => showTicket(btn.dataset.ticket));
  });
}

async function showMyTickets() {
  view = 'tickets';
  drawNav();
  const { tickets } = await api.get('/api/tickets');
  app.innerHTML = `
    <div class="row spread"><h2>My tickets</h2>
      <button id="new-ticket" class="btn">New ticket</button></div>
    ${ticketTable(tickets, 'No tickets yet — open your first one.')}`;
  document.getElementById('new-ticket').addEventListener('click', showNewTicket);
  bindTicketButtons();
}

function showNewTicket() {
  view = 'new';
  drawNav();
  app.innerHTML = `
    <h2>New ticket</h2>
    <form id="ticket-form" class="card">
      <label class="field"><span>Subject</span>
        <input name="subject" required minlength="3" maxlength="160" /></label>
      <label class="field"><span>How can we help?</span>
        <textarea name="body" required rows="5" maxlength="5000"></textarea></label>
      <div class="row">
        <label class="field"><span>Priority</span>
          <select name="priority">${PRIORITIES.map((p) => `<option ${p === 'normal' ? 'selected' : ''}>${p}</option>`).join('')}</select></label>
        <label class="field"><span>Category</span>
          <select name="category">${CATEGORIES.map((c) => `<option>${c}</option>`).join('')}</select></label>
      </div>
      <button class="btn" type="submit">Submit ticket</button>
    </form>`;
  document.getElementById('ticket-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.target).entries());
    try {
      const { ticket } = await api.post('/api/tickets', payload);
      toast(`Ticket ${ticket.id} created`);
      showTicket(ticket.id);
    } catch (error) {
      toast(errorText(error), true);
    }
  });
}

async function showQueue() {
  view = 'queue';
  drawNav();
  const params = new URLSearchParams();
  const status = document.getElementById('filter-status')?.value;
  const priority = document.getElementById('filter-priority')?.value;
  if (status) params.set('status', status);
  if (priority) params.set('priority', priority);
  const { tickets } = await api.get(`/api/agent/queue?${params}`);
  app.innerHTML = `
    <h2>Agent queue</h2>
    <div class="row" style="margin-bottom:1rem">
      <label>Status <select id="filter-status">
        <option value="">all</option>
        ${STATUSES.map((s) => `<option ${s === status ? 'selected' : ''}>${s}</option>`).join('')}
      </select></label>
      <label>Priority <select id="filter-priority">
        <option value="">all</option>
        ${PRIORITIES.map((p) => `<option ${p === priority ? 'selected' : ''}>${p}</option>`).join('')}
      </select></label>
      <span class="muted">Breached tickets first, then oldest.</span>
    </div>
    ${ticketTable(tickets, 'Queue is empty. 🎉')}`;
  document.getElementById('filter-status').addEventListener('change', showQueue);
  document.getElementById('filter-priority').addEventListener('change', showQueue);
  bindTicketButtons();
}

function messageHtml(message) {
  const internal = message.visibility === 'internal';
  return `<article class="card" ${internal ? 'style="border-color:var(--warn);background:rgba(251,191,36,0.07)"' : ''}>
    <div class="row spread">
      <strong>${esc(message.author.display_name)}</strong>
      <span>${internal ? badge('internal note — hidden from customer', 'badge-warn') : badge(message.is_agent ? 'agent' : 'customer')}
      <small class="muted">${esc(new Date(message.created_at).toLocaleString())}</small></span>
    </div>
    <p style="white-space:pre-wrap">${esc(message.body)}</p>
  </article>`;
}

async function showTicket(id) {
  const { ticket } = await api.get(`/api/tickets/${id}`);
  const mine = ticket.requester_id === profile.user_id;
  let agents = [];
  let canned = [];
  if (isAgent()) {
    agents = (await api.get('/api/agents')).agents;
    canned = (await api.get('/api/canned-replies')).canned_replies;
  }
  const canRate = mine && ['resolved', 'closed'].includes(ticket.status);
  app.innerHTML = `
    <button id="back" class="btn btn-ghost btn-small">← Back</button>
    <div class="row spread"><h2>${esc(ticket.id)} · ${esc(ticket.subject)}</h2>
      <span>${priorityBadge(ticket.priority)} ${statusBadge(ticket.status)} ${slaBadge(ticket)}</span></div>
    <p class="muted">${esc(ticket.category)} · opened by ${esc(ticket.requester.display_name)}
      ${ticket.assignee ? `· assigned to ${esc(ticket.assignee.display_name)}` : '· unassigned'}
      · first response due ${esc(new Date(ticket.sla.first_response_due_at).toLocaleString())}
      · resolution due ${esc(new Date(ticket.sla.due_at).toLocaleString())}</p>
    <article class="card"><p style="white-space:pre-wrap">${esc(ticket.body)}</p></article>
    ${ticket.messages.map(messageHtml).join('')}
    ${ticket.rating ? `<p>⭐ Customer rating: <strong>${ticket.rating}/5</strong> ${esc(ticket.rating_comment)}</p>` : ''}
    ${isAgent() ? `
    <section class="card">
      <h3>Agent workspace</h3>
      <div class="row">
        <label>Status <select id="status-select">
          ${STATUSES.map((s) => `<option ${s === ticket.status ? 'selected' : ''}>${s}</option>`).join('')}
        </select></label>
        <button id="set-status" class="btn btn-ghost btn-small">Update status</button>
        <label>Assignee <select id="assignee-select">
          ${agents.map((a) => `<option value="${a.user_id}" ${a.user_id === ticket.assignee_id ? 'selected' : ''}>${esc(a.display_name)}</option>`).join('')}
        </select></label>
        <button id="assign" class="btn btn-ghost btn-small">Assign</button>
        <button id="assign-me" class="btn btn-ghost btn-small">Assign to me</button>
      </div>
      <div class="row" style="margin-top:.8rem">
        <label>Canned reply <select id="canned-select">
          <option value="">choose…</option>
          ${canned.map((c) => `<option value="${esc(c.id)}">${esc(c.name)}</option>`).join('')}
        </select></label>
        <button id="canned-insert" class="btn btn-ghost btn-small">Insert into reply</button>
        <button id="canned-send" class="btn btn-ghost btn-small">Send canned reply</button>
      </div>
    </section>` : ''}
    ${ticket.status !== 'closed' ? `
    <form id="reply-form" class="card">
      <label class="field"><span>${isAgent() ? 'Public reply (customer sees this)' : 'Reply'}</span>
        <textarea id="reply-body" required rows="4" maxlength="5000"></textarea></label>
      <button class="btn" type="submit">Send reply</button>
    </form>` : '<p class="muted">This ticket is closed.</p>'}
    ${isAgent() ? `
    <form id="note-form" class="card" style="border-color:var(--warn)">
      <label class="field"><span>Internal note (agents only)</span>
        <textarea id="note-body" required rows="3" maxlength="5000"></textarea></label>
      <button class="btn btn-ghost" type="submit">Add internal note</button>
    </form>` : ''}
    ${!isAgent() || mine ? `
    <div class="row">
      ${ticket.status !== 'closed' ? '<button id="close-ticket" class="btn btn-ghost">Close ticket</button>' : ''}
      ${['resolved', 'closed'].includes(ticket.status) ? '<button id="reopen-ticket" class="btn btn-ghost">Reopen ticket</button>' : ''}
    </div>` : ''}
    ${canRate ? `
    <form id="csat-form" class="card">
      <h3>How was our support?</h3>
      <div class="row" role="radiogroup" aria-label="Rating">
        ${[1, 2, 3, 4, 5].map((n) => `<label><input type="radio" name="score" value="${n}" ${n === (ticket.rating || 5) ? 'checked' : ''} style="width:auto" /> ${n}⭐</label>`).join('')}
      </div>
      <label class="field"><span>Comment (optional)</span>
        <input name="comment" maxlength="500" value="${esc(ticket.rating_comment)}" /></label>
      <button class="btn" type="submit">${ticket.rating ? 'Update rating' : 'Submit rating'}</button>
    </form>` : ''}`;

  document.getElementById('back').addEventListener('click', () => (isAgent() && view === 'queue' ? showQueue() : showMyTickets()));
  const reload = () => { refreshBell(); showTicket(id); };
  const act = async (fn, message) => {
    try { await fn(); toast(message); reload(); } catch (error) { toast(errorText(error), true); }
  };
  document.getElementById('reply-form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    act(() => api.post(`/api/tickets/${id}/messages`, { body: document.getElementById('reply-body').value }), 'Reply sent');
  });
  document.getElementById('note-form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    act(() => api.post(`/api/tickets/${id}/internal-notes`, { body: document.getElementById('note-body').value }), 'Internal note added');
  });
  document.getElementById('set-status')?.addEventListener('click', () =>
    act(() => api.post(`/api/tickets/${id}/status`, { status: document.getElementById('status-select').value }), 'Status updated'));
  document.getElementById('assign')?.addEventListener('click', () =>
    act(() => api.post(`/api/tickets/${id}/assign`, { assignee_id: Number(document.getElementById('assignee-select').value) }), 'Assigned'));
  document.getElementById('assign-me')?.addEventListener('click', () =>
    act(() => api.post(`/api/tickets/${id}/assign`, {}), 'Assigned to you'));
  document.getElementById('canned-insert')?.addEventListener('click', async () => {
    const cannedId = document.getElementById('canned-select').value;
    if (!cannedId) return toast('Choose a canned reply first', true);
    try {
      const { body } = await api.post(`/api/tickets/${id}/canned-reply/preview`, { canned_id: cannedId });
      document.getElementById('reply-body').value = body;
    } catch (error) { toast(errorText(error), true); }
  });
  document.getElementById('canned-send')?.addEventListener('click', () => {
    const cannedId = document.getElementById('canned-select').value;
    if (!cannedId) return toast('Choose a canned reply first', true);
    act(() => api.post(`/api/tickets/${id}/canned-reply`, { canned_id: cannedId }), 'Canned reply sent');
  });
  document.getElementById('close-ticket')?.addEventListener('click', () =>
    act(() => api.post(`/api/tickets/${id}/status`, { status: 'closed' }), 'Ticket closed'));
  document.getElementById('reopen-ticket')?.addEventListener('click', () =>
    act(() => api.post(`/api/tickets/${id}/status`, { status: 'open' }), 'Ticket reopened'));
  document.getElementById('csat-form')?.addEventListener('submit', (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    act(() => api.post(`/api/tickets/${id}/rate`, {
      score: Number(form.get('score')), comment: form.get('comment') || '',
    }), 'Thanks for your feedback!');
  });
}

async function showCanned() {
  view = 'canned';
  drawNav();
  const { canned_replies: canned } = await api.get('/api/canned-replies');
  app.innerHTML = `
    <h2>Canned replies</h2>
    <p class="muted">Placeholders: <code>{requester}</code> <code>{ticket_id}</code>
      <code>{subject}</code> <code>{category}</code> <code>{priority}</code> <code>{agent}</code></p>
    ${canned.map((c) => `<article class="card">
      <div class="row spread"><strong>${esc(c.name)}</strong>
        <button class="btn btn-ghost btn-small" data-delete-canned="${esc(c.id)}">Delete</button></div>
      <p style="white-space:pre-wrap">${esc(c.body)}</p></article>`).join('') || '<p class="muted">None yet.</p>'}
    <form id="canned-form" class="card">
      <h3>New canned reply</h3>
      <label class="field"><span>Name</span><input name="name" required maxlength="80" /></label>
      <label class="field"><span>Body</span><textarea name="body" required rows="4" maxlength="5000"></textarea></label>
      <button class="btn" type="submit">Create</button>
    </form>`;
  document.getElementById('canned-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    try {
      await api.post('/api/canned-replies', Object.fromEntries(new FormData(event.target).entries()));
      toast('Canned reply created');
      showCanned();
    } catch (error) { toast(errorText(error), true); }
  });
  app.querySelectorAll('[data-delete-canned]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try { await api.delete(`/api/canned-replies/${btn.dataset.deleteCanned}`); showCanned(); }
      catch (error) { toast(errorText(error), true); }
    });
  });
}

async function showStats() {
  view = 'stats';
  drawNav();
  const { stats } = await api.get('/api/agent/stats');
  const card = (label, value) => `<div class="card"><div class="stat">${esc(value)}</div><p class="muted">${esc(label)}</p></div>`;
  app.innerHTML = `
    <h2>Support stats</h2>
    <div class="grid">
      ${card('Open tickets', stats.open)}
      ${card('SLA breached (open)', stats.breached)}
      ${card('Unassigned', stats.unassigned)}
      ${card('Resolved', stats.resolved)}
      ${card('Closed', stats.closed)}
      ${card('Average CSAT', stats.csat_average === null ? '—' : `${stats.csat_average}/5`)}
      ${card('CSAT ratings', stats.csat_count)}
      ${card('Satisfied (4–5⭐)', stats.csat_satisfied_percent === null ? '—' : `${stats.csat_satisfied_percent}%`)}
    </div>`;
}

function drawNav() {
  const items = isAgent()
    ? [
        { id: 'queue', label: 'Queue' },
        { id: 'tickets', label: 'My tickets' },
        { id: 'new', label: 'New ticket' },
        { id: 'canned', label: 'Canned replies' },
        { id: 'stats', label: 'Stats' },
      ]
    : [
        { id: 'tickets', label: 'My tickets' },
        { id: 'new', label: 'New ticket' },
      ];
  setNav(items, view, (id) => {
    ({ queue: showQueue, tickets: showMyTickets, new: showNewTicket, canned: showCanned, stats: showStats })[id]();
  });
}

boot({
  hero: `
    <h1>Support that <span class="gradient-text">answers fast</span></h1>
    <p class="muted">Open a ticket, track replies, and rate the help you got.
      Agents work a queue with SLA badges, internal notes and canned replies —
      powered by spanstack-helpdesk.</p>
    <p class="muted">Demo: <code>agent@demo.local</code> / <code>customer@demo.local</code>
      with password <code>demo-password-123</code> (seed with <code>SPANSTACK_SEED_DEMO=1</code>).</p>`,
  render: async (me) => {
    profile = me;
    if (isAgent()) await showQueue();
    else await showMyTickets();
  },
});
