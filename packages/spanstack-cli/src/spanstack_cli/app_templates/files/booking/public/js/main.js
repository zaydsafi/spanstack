// __APP_TITLE__ frontend — services, slot picker, my appointments, admin.
// Built with Spanstack: @spanstack/client + auth + i18n via /shared.js.
import {
  api, auth, boot, esc, errorText, refreshBell, setNav, t, toast,
} from '/shared.js';

const app = document.getElementById('app');
const hero = `
  <h1>Book your <span class="gradient-text">appointment</span></h1>
  <p class="muted">Pick a service, choose a resource and a time that suits
  you. Free cancellation until 24 hours before your appointment.</p>`;

let profile = null;
let showAuth = null;
let view = 'book';
let catalog = { services: [], resources: [] };
let selection = { serviceId: '', resourceId: '', date: '', slot: null, slots: [] };

function tomorrowIso() {
  const d = new Date(Date.now() + 24 * 3600 * 1000);
  return d.toISOString().slice(0, 10);
}

function money(price, currency) {
  return `${esc(currency || 'USD')} ${esc(price)}`;
}

function fmtWhen(iso, timezone) {
  try {
    return new Intl.DateTimeFormat(undefined, {
      weekday: 'short', year: 'numeric', month: 'short', day: 'numeric',
      hour: '2-digit', minute: '2-digit', timeZone: timezone || undefined,
      timeZoneName: 'short',
    }).format(new Date(iso));
  } catch {
    return new Date(iso).toLocaleString();
  }
}

function fmtTime(iso, timezone) {
  try {
    return new Intl.DateTimeFormat(undefined, {
      hour: '2-digit', minute: '2-digit', timeZone: timezone || undefined,
    }).format(new Date(iso));
  } catch {
    return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }
}

function nav() {
  if (!profile) return; // boot() sets the guest Log in nav
  const items = [
    { id: 'book', label: 'Book' },
    { id: 'mine', label: 'My appointments' },
  ];
  if (profile.role === 'admin') items.push({ id: 'admin', label: 'Admin' });
  setNav(items, view, (id) => { view = id; render(); });
}

async function render() {
  nav();
  try {
    if (view === 'mine' && profile) await renderMine();
    else if (view === 'admin' && profile?.role === 'admin') await renderAdmin();
    else await renderBook();
  } catch (error) {
    toast(errorText(error), true);
  }
}

// ---------------------------------------------------------------- book view
async function renderBook() {
  catalog = {
    services: (await api.get('/api/services')).services,
    resources: (await api.get('/api/resources')).resources,
  };
  if (!selection.serviceId && catalog.services.length) {
    selection.serviceId = catalog.services[0].id;
  }
  if (!selection.resourceId && catalog.resources.length) {
    selection.resourceId = catalog.resources[0].id;
  }
  if (!selection.date) selection.date = tomorrowIso();

  app.innerHTML = `
    <h2>Services</h2>
    <div class="grid" id="services">
      ${catalog.services.map((s) => `
        <article class="card">
          <div class="row spread"><strong>${esc(s.name)}</strong>
            <span class="price">${money(s.price, s.currency)}</span></div>
          <p class="muted">${esc(s.description)}</p>
          <p><span class="badge">${esc(s.duration_minutes)} min</span></p>
          <button class="btn ${s.id === selection.serviceId ? '' : 'btn-ghost'} btn-small"
            data-service="${esc(s.id)}">
            ${s.id === selection.serviceId ? 'Selected' : 'Choose'}</button>
        </article>`).join('') || '<p class="muted">No services yet. An admin can add them.</p>'}
    </div>
    <h2>Resources</h2>
    <div class="grid" id="resources">
      ${catalog.resources.map((r) => `
        <article class="card">
          <strong>${esc(r.name)}</strong>
          <p class="muted">${esc(r.description)}</p>
          <p class="muted" style="font-size:.85rem">${esc(r.availability_summary)}
            · ${esc(r.timezone)}${r.capacity > 1 ? ` · ${esc(r.capacity)} places` : ''}</p>
          <button class="btn ${r.id === selection.resourceId ? '' : 'btn-ghost'} btn-small"
            data-resource="${esc(r.id)}">
            ${r.id === selection.resourceId ? 'Selected' : 'Choose'}</button>
        </article>`).join('') || '<p class="muted">No resources yet. An admin can add them.</p>'}
    </div>
    <section class="card">
      <h3>Pick a time</h3>
      <div class="row">
        <label class="field" style="min-width:200px"><span>Date</span>
          <input id="slot-date" type="date" value="${esc(selection.date)}" /></label>
        <span class="muted" id="slot-meta"></span>
      </div>
      <div id="slots"><p class="muted">${esc(t('loading'))}</p></div>
      <div id="confirm"></div>
    </section>`;

  app.querySelectorAll('[data-service]').forEach((btn) => {
    btn.addEventListener('click', () => {
      selection.serviceId = btn.dataset.service;
      selection.slot = null;
      renderBook().catch((e) => toast(errorText(e), true));
    });
  });
  app.querySelectorAll('[data-resource]').forEach((btn) => {
    btn.addEventListener('click', () => {
      selection.resourceId = btn.dataset.resource;
      selection.slot = null;
      renderBook().catch((e) => toast(errorText(e), true));
    });
  });
  document.getElementById('slot-date').addEventListener('change', (event) => {
    selection.date = event.target.value;
    selection.slot = null;
    loadSlots().catch((e) => toast(errorText(e), true));
  });
  await loadSlots();
}

async function loadSlots() {
  const box = document.getElementById('slots');
  const meta = document.getElementById('slot-meta');
  const confirm = document.getElementById('confirm');
  if (!box) return;
  confirm.innerHTML = '';
  if (!selection.serviceId || !selection.resourceId) {
    box.innerHTML = '<p class="muted">Choose a service and a resource first.</p>';
    return;
  }
  const data = await api.get(
    `/api/resources/${encodeURIComponent(selection.resourceId)}/slots`
    + `?date=${encodeURIComponent(selection.date)}`
    + `&service_id=${encodeURIComponent(selection.serviceId)}`,
  );
  selection.slots = data.slots;
  const resource = catalog.resources.find((r) => r.id === selection.resourceId);
  meta.textContent = `${data.duration_minutes} min slots · times in ${data.timezone}`;
  if (!data.slots.length) {
    box.innerHTML = '<p class="muted">No free slots on this date. Try another day.</p>';
    return;
  }
  box.innerHTML = `<div class="slot-grid">${data.slots.map((slot, i) => `
    <button type="button" class="slot ${selection.slot?.start === slot.start ? 'is-active' : ''}"
      data-slot="${i}">${esc(fmtTime(slot.start, data.timezone))}</button>`).join('')}</div>`;
  box.querySelectorAll('[data-slot]').forEach((btn) => {
    btn.addEventListener('click', () => {
      selection.slot = data.slots[Number(btn.dataset.slot)];
      box.querySelectorAll('.slot').forEach((el) => el.classList.remove('is-active'));
      btn.classList.add('is-active');
      drawConfirm(resource, data.timezone);
    });
  });
}

function drawConfirm(resource, timezone) {
  const service = catalog.services.find((s) => s.id === selection.serviceId);
  const confirm = document.getElementById('confirm');
  confirm.innerHTML = `
    <hr style="border-color:var(--border)" />
    <p><strong>${esc(service?.name || '')}</strong> at
      <strong>${esc(resource?.name || '')}</strong><br />
      <span class="muted">${esc(fmtWhen(selection.slot.start, timezone))}
      · ${money(service?.price, service?.currency)}</span></p>
    <label class="field"><span>Notes (optional)</span>
      <input id="book-notes" maxlength="500" placeholder="Anything we should know?" /></label>
    <button id="book-now" class="btn">${profile ? 'Confirm booking' : 'Log in to book'}</button>
    <p class="muted" style="font-size:.85rem">Free cancellation until 24h before start;
      later cancellations are charged 50% of the price.</p>`;
  document.getElementById('book-now').addEventListener('click', async () => {
    if (!profile) { showAuth?.(); return; }
    try {
      const data = await api.post('/api/appointments', {
        service_id: selection.serviceId,
        resource_id: selection.resourceId,
        start: selection.slot.start,
        notes: document.getElementById('book-notes').value,
      });
      toast(`Booked: ${data.appointment.service_name} on `
        + fmtWhen(data.appointment.start, timezone));
      selection.slot = null;
      refreshBell();
      view = 'mine';
      await render();
    } catch (error) {
      toast(errorText(error), true);
      loadSlots().catch(() => {});
    }
  });
}

// ---------------------------------------------------------------- mine view
function appointmentCard(a, { admin = false } = {}) {
  const badge = a.status === 'booked'
    ? '<span class="badge badge-ok">booked</span>'
    : `<span class="badge badge-danger">${esc(a.status)}</span>`;
  return `
    <article class="card">
      <div class="row spread">
        <strong>${esc(a.service_name)}</strong> ${badge}
      </div>
      <p class="muted">${esc(a.resource_name)} ·
        ${esc(fmtWhen(a.start))} – ${esc(fmtTime(a.end))} ·
        ${money(a.price, a.currency)}
        ${admin ? `· ${esc(a.customer?.display_name || a.customer_name)}` : ''}</p>
      ${a.notes ? `<p class="muted">${esc(a.notes)}</p>` : ''}
      ${a.cancellation ? `<p class="muted">${esc(a.cancellation.note)}</p>` : ''}
      <div class="row">
        ${a.status === 'booked' ? `
          <button class="btn btn-danger btn-small" data-cancel="${esc(a.id)}">
            Cancel appointment</button>` : ''}
        <button class="btn btn-ghost btn-small" data-ics="${esc(a.id)}">
          Download .ics</button>
      </div>
    </article>`;
}

function bindAppointmentActions(root, refresh) {
  root.querySelectorAll('[data-cancel]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      if (!window.confirm('Cancel this appointment?')) return;
      try {
        const data = await api.post(
          `/api/appointments/${encodeURIComponent(btn.dataset.cancel)}/cancel`, {},
        );
        toast(data.cancellation.note);
        refreshBell();
        await refresh();
      } catch (error) { toast(errorText(error), true); }
    });
  });
  root.querySelectorAll('[data-ics]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        const raw = await api.get(
          `/api/appointments/${encodeURIComponent(btn.dataset.ics)}/ics`, { raw: true },
        );
        const blob = new Blob([raw.body], { type: 'text/calendar' });
        const link = document.createElement('a');
        link.href = URL.createObjectURL(blob);
        link.download = `appointment-${btn.dataset.ics}.ics`;
        link.click();
        URL.revokeObjectURL(link.href);
      } catch (error) { toast(errorText(error), true); }
    });
  });
}

async function renderMine() {
  const data = await api.get('/api/appointments/mine');
  const upcoming = data.appointments.filter(
    (a) => a.status === 'booked' && new Date(a.start) >= new Date(),
  );
  const rest = data.appointments.filter((a) => !upcoming.includes(a));
  app.innerHTML = `
    <h2>My appointments</h2>
    <h3>Upcoming</h3>
    ${upcoming.map((a) => appointmentCard(a)).join('')
      || '<p class="muted">Nothing upcoming. Book a slot from the Book tab.</p>'}
    <h3>History</h3>
    ${rest.map((a) => appointmentCard(a)).join('')
      || '<p class="muted">No past appointments.</p>'}`;
  bindAppointmentActions(app, renderMine);
}

// ---------------------------------------------------------------- admin view
async function renderAdmin() {
  const [schedule, adminData] = await Promise.all([
    api.get('/api/admin/appointments'),
    api.get('/api/admin/resources'),
  ]);
  app.innerHTML = `
    <h2>Admin</h2>
    <section class="card">
      <h3>Schedule</h3>
      <div class="row">
        <label class="field"><span>Filter by date</span>
          <input id="admin-date" type="date" /></label>
        <label class="field"><span>Resource</span>
          <select id="admin-resource">
            <option value="">All resources</option>
            ${adminData.resources.map((r) => `
              <option value="${esc(r.id)}">${esc(r.name)}</option>`).join('')}
          </select></label>
        <button id="admin-filter" class="btn btn-ghost btn-small">Filter</button>
      </div>
      <div id="admin-schedule">
        ${schedule.appointments.map((a) => appointmentCard(a, { admin: true })).join('')
          || '<p class="muted">No appointments yet.</p>'}
      </div>
    </section>
    <section class="card">
      <h3>Resources</h3>
      ${adminData.resources.map((r) => `
        <div class="row spread">
          <span><strong>${esc(r.name)}</strong>
            <span class="muted">${esc(r.availability_summary)} · ${esc(r.timezone)}
            ${r.active ? '' : '· inactive'}</span></span>
          <button class="btn btn-ghost btn-small" data-toggle-resource="${esc(r.id)}"
            data-active="${r.active ? '1' : ''}">
            ${r.active ? 'Deactivate' : 'Activate'}</button>
        </div>`).join('') || '<p class="muted">No resources yet.</p>'}
      <h4>Add resource</h4>
      <form id="resource-form">
        <label class="field"><span>Name</span><input name="name" required /></label>
        <label class="field"><span>Description</span><input name="description" /></label>
        <div class="row">
          <label class="field"><span>Timezone (IANA)</span>
            <input name="timezone" value="UTC" required /></label>
          <label class="field"><span>Capacity</span>
            <input name="capacity" type="number" min="1" value="1" /></label>
          <label class="field"><span>Buffer after (min)</span>
            <input name="buffer_after_minutes" type="number" min="0" value="0" /></label>
        </div>
        <div class="row">
          <label class="field"><span>Opens</span>
            <input name="open_time" type="time" value="09:00" /></label>
          <label class="field"><span>Closes</span>
            <input name="close_time" type="time" value="17:00" /></label>
        </div>
        <div class="row" id="resource-days">
          ${['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'].map((day, i) => `
            <label><input type="checkbox" value="${i}" ${i < 5 ? 'checked' : ''}
              style="width:auto" /> ${day}</label>`).join('')}
        </div>
        <p><button class="btn" type="submit">Add resource</button></p>
      </form>
    </section>
    <section class="card">
      <h3>Services</h3>
      ${adminData.services.map((s) => `
        <div class="row spread">
          <span><strong>${esc(s.name)}</strong>
            <span class="muted">${esc(s.duration_minutes)} min ·
            ${money(s.price, s.currency)}${s.active ? '' : ' · inactive'}</span></span>
          <button class="btn btn-ghost btn-small" data-toggle-service="${esc(s.id)}"
            data-active="${s.active ? '1' : ''}">
            ${s.active ? 'Deactivate' : 'Activate'}</button>
        </div>`).join('') || '<p class="muted">No services yet.</p>'}
      <h4>Add service</h4>
      <form id="service-form">
        <label class="field"><span>Name</span><input name="name" required /></label>
        <label class="field"><span>Description</span><input name="description" /></label>
        <div class="row">
          <label class="field"><span>Duration (minutes)</span>
            <input name="duration_minutes" type="number" min="5" max="480" value="30" /></label>
          <label class="field"><span>Price</span>
            <input name="price" type="number" min="0" step="0.01" value="0" /></label>
          <label class="field"><span>Currency</span>
            <input name="currency" value="USD" maxlength="3" /></label>
        </div>
        <button class="btn" type="submit">Add service</button>
      </form>
    </section>`;

  const bindSchedule = () => bindAppointmentActions(
    document.getElementById('admin-schedule'), renderAdmin,
  );
  bindSchedule();
  document.getElementById('admin-filter').addEventListener('click', async () => {
    const params = new URLSearchParams();
    const dateValue = document.getElementById('admin-date').value;
    const resourceValue = document.getElementById('admin-resource').value;
    if (dateValue) params.set('date', dateValue);
    if (resourceValue) params.set('resource_id', resourceValue);
    try {
      const data = await api.get(`/api/admin/appointments?${params}`);
      document.getElementById('admin-schedule').innerHTML =
        data.appointments.map((a) => appointmentCard(a, { admin: true })).join('')
        || '<p class="muted">No appointments match.</p>';
      bindSchedule();
    } catch (error) { toast(errorText(error), true); }
  });
  app.querySelectorAll('[data-toggle-resource]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api.patch(`/api/admin/resources/${encodeURIComponent(btn.dataset.toggleResource)}`,
          { active: !btn.dataset.active });
        await renderAdmin();
      } catch (error) { toast(errorText(error), true); }
    });
  });
  app.querySelectorAll('[data-toggle-service]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      try {
        await api.patch(`/api/admin/services/${encodeURIComponent(btn.dataset.toggleService)}`,
          { active: !btn.dataset.active });
        await renderAdmin();
      } catch (error) { toast(errorText(error), true); }
    });
  });
  document.getElementById('resource-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.target).entries());
    const days = [...document.querySelectorAll('#resource-days input:checked')]
      .map((el) => Number(el.value));
    try {
      await api.post('/api/admin/resources', {
        ...form,
        capacity: Number(form.capacity),
        buffer_after_minutes: Number(form.buffer_after_minutes),
        days,
      });
      toast('Resource added.');
      await renderAdmin();
    } catch (error) { toast(errorText(error), true); }
  });
  document.getElementById('service-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = Object.fromEntries(new FormData(event.target).entries());
    try {
      await api.post('/api/admin/services', {
        ...form,
        duration_minutes: Number(form.duration_minutes),
        price: Number(form.price),
      });
      toast('Service added.');
      await renderAdmin();
    } catch (error) { toast(errorText(error), true); }
  });
}

boot({
  hero,
  render: async (signedIn) => {
    profile = signedIn;
    view = 'book';
    await render();
  },
  renderGuest: async (openAuth) => {
    profile = null;
    showAuth = openAuth;
    view = 'book';
    await renderBook();
  },
}).catch((error) => toast(errorText(error), true));

// `auth` is wired by boot(); referenced here so linters keep the import.
void auth;
