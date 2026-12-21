// __APP_TITLE__ frontend — vanilla JS on the Spanstack SDK shell
// (shared.js).  Guests can browse the catalog; cart/checkout/orders
// need an account; admins manage products and order statuses.
import { api, boot, errorText, esc, refreshBell, setNav, toast } from '/shared.js';

const app = document.getElementById('app');
let profile = null;
let showAuth = null;
let view = 'shop';
let search = '';
let category = '';
let editingProduct = null;

const money = (formatted) => `<span class="price">${esc(formatted)}</span>`;
const statusBadge = (status) => {
  const kind = status === 'delivered' ? 'badge-ok'
    : status === 'cancelled' ? 'badge-danger'
    : status === 'paid' ? 'badge-ok' : 'badge-warn';
  return `<span class="badge ${kind}">${esc(status)}</span>`;
};

function nav() {
  const items = [{ id: 'shop', label: 'Shop' }];
  if (profile) {
    items.push({ id: 'cart', label: 'Cart' }, { id: 'orders', label: 'My orders' });
    if (profile.role === 'admin') items.push({ id: 'admin', label: 'Admin' });
  }
  setNav(items, view, (id) => { view = id; render(); });
}

function productCard(product) {
  const first = product.variants.find((v) => v.stock > 0) || product.variants[0];
  return `<article class="card">
    <div class="row spread"><strong>${esc(product.name)}</strong>
      <span class="badge">${esc(product.category)}</span></div>
    <p class="muted">${esc(product.description)}</p>
    <p>${product.variants.length > 1
      ? `from ${money(product.price_from_formatted)}`
      : money(first.price_formatted)}
      <span class="muted">· ${product.total_stock > 0
        ? `${product.total_stock} in stock` : 'out of stock'}</span></p>
    <div class="row">
      <select data-variant="${esc(product.id)}" aria-label="Variant for ${esc(product.name)}"
        style="flex:2;min-width:140px">
        ${product.variants.map((v) => `<option value="${esc(v.sku)}"
          ${v.stock === 0 ? 'disabled' : ''}>
          ${esc(v.name || v.sku)} — ${esc(v.price_formatted)}
          ${v.stock === 0 ? '(out of stock)' : `(${v.stock} left)`}</option>`).join('')}
      </select>
      <input data-qty="${esc(product.id)}" type="number" min="1" max="999" value="1"
        aria-label="Quantity" style="width:72px" />
      <button class="btn" data-add="${esc(product.id)}"
        ${product.total_stock === 0 ? 'disabled' : ''}>
        ${profile ? 'Add to cart' : 'Log in to buy'}</button>
    </div>
  </article>`;
}

async function renderShop() {
  const params = new URLSearchParams();
  if (search) params.set('q', search);
  if (category) params.set('category', category);
  const data = await api.get(`/api/products${params.toString() ? `?${params}` : ''}`);
  app.innerHTML = `
    <div class="row spread"><h2>Shop</h2>
      ${profile ? '' : '<span class="badge badge-warn">guest — log in to buy</span>'}</div>
    <form id="search-form" class="row">
      <input name="q" placeholder="Search products…" value="${esc(search)}"
        style="flex:2;min-width:180px" />
      <select name="category">
        <option value="">All categories</option>
        ${data.categories.map((c) => `<option value="${esc(c)}"
          ${c === category ? 'selected' : ''}>${esc(c)}</option>`).join('')}
      </select>
      <button class="btn" type="submit">Search</button>
      ${search || category ? '<button class="btn btn-ghost" type="button" id="clear-search">Clear</button>' : ''}
    </form>
    <p class="muted">Free shipping over $75 · 10% sales tax · try coupon
      <code>WELCOME10</code> for 10% off (demo seed).</p>
    <div class="grid" style="margin-top:1rem">
      ${data.products.map(productCard).join('') ||
        '<p class="muted">No products match your search.</p>'}
    </div>`;
  document.getElementById('search-form').addEventListener('submit', (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    search = String(form.get('q') || '');
    category = String(form.get('category') || '');
    render();
  });
  const clear = document.getElementById('clear-search');
  if (clear) clear.addEventListener('click', () => { search = ''; category = ''; render(); });
  app.querySelectorAll('[data-add]').forEach((btn) => btn.addEventListener('click', async () => {
    if (!profile) { showAuth(); return; }
    const id = btn.dataset.add;
    const sku = app.querySelector(`[data-variant="${CSS.escape(id)}"]`).value;
    const quantity = Number(app.querySelector(`[data-qty="${CSS.escape(id)}"]`).value) || 1;
    btn.disabled = true;
    try {
      const { cart } = await api.post('/api/cart/items', { sku, quantity });
      toast(`Added to cart (${cart.item_count} item(s))`);
    } catch (e) { toast(errorText(e), true); }
    btn.disabled = false;
  }));
}

function totalsTable(totals) {
  if (!totals) return '';
  const row = (label, value, strong = false) => `
    <div class="row spread"><span class="${strong ? '' : 'muted'}">${label}</span>
      <span class="${strong ? 'price' : ''}">${esc(value)}</span></div>`;
  return `<div style="display:grid;gap:.35rem">
    ${row('Subtotal', totals.formatted.subtotal)}
    ${totals.coupon_code ? row(`Discount (${totals.coupon_code})`,
      `−${totals.formatted.discount}`) : ''}
    ${row('Shipping', totals.formatted.shipping)}
    ${row('Sales tax (10%)', totals.formatted.tax)}
    ${row('Total', totals.formatted.total, true)}
  </div>`;
}

async function renderCart() {
  const { cart } = await api.get('/api/cart');
  if (!cart.items.length) {
    app.innerHTML = `<section class="card"><h2>Your cart is empty</h2>
      <p class="muted">Browse the shop and add something you like.</p>
      <button class="btn" id="go-shop">Go to shop</button></section>`;
    document.getElementById('go-shop').addEventListener('click', () => {
      view = 'shop'; render();
    });
    return;
  }
  app.innerHTML = `
    <h2>Cart</h2>
    <section class="card">
      <table><thead><tr><th>Item</th><th>Unit price</th><th>Quantity</th>
        <th>Line total</th><th></th></tr></thead>
      <tbody>${cart.items.map((item) => `<tr>
        <td>${esc(item.name)}<br /><small class="muted">${esc(item.sku)} ·
          ${item.stock} in stock</small></td>
        <td>${esc(item.unit_price_formatted)}</td>
        <td><div class="row">
          <button class="btn btn-ghost btn-small" data-dec="${esc(item.sku)}">−</button>
          <strong>${item.quantity}</strong>
          <button class="btn btn-ghost btn-small" data-inc="${esc(item.sku)}">+</button>
        </div></td>
        <td>${money(item.line_total_formatted)}</td>
        <td><button class="btn btn-ghost btn-small" data-remove="${esc(item.sku)}">
          Remove</button></td>
      </tr>`).join('')}</tbody></table>
      ${cart.coupon_error ? `<p class="field-error">${esc(cart.coupon_error)}</p>` : ''}
      ${cart.coupon_code
        ? `<div class="row" style="margin-top:.8rem">
             <span class="badge badge-ok">${esc(cart.coupon_code)} applied</span>
             <button class="btn btn-ghost btn-small" id="remove-coupon">Remove coupon</button>
           </div>`
        : `<form id="coupon-form" class="row" style="margin-top:.8rem">
             <input name="code" placeholder="Coupon code (try WELCOME10)"
               style="flex:2;min-width:180px" />
             <button class="btn btn-ghost" type="submit">Apply coupon</button>
           </form>`}
      <div style="margin-top:1rem">${totalsTable(cart.totals)}</div>
    </section>
    <section class="card"><h3>Checkout</h3>
      <p class="muted">Mock payment — the order is marked paid without charging a card.</p>
      <form id="checkout-form">
        <label class="field"><span>Full name</span>
          <input name="name" required maxlength="80"
            value="${esc(profile.display_name)}" /></label>
        <label class="field"><span>Address</span>
          <input name="address" required maxlength="200" placeholder="12 Market Street" /></label>
        <div class="row">
          <label class="field" style="flex:2"><span>City</span>
            <input name="city" required maxlength="80" /></label>
          <label class="field" style="flex:1"><span>Postal code</span>
            <input name="postal_code" maxlength="20" /></label>
        </div>
        <button class="btn" type="submit">Place order · ${esc(cart.totals.formatted.total)}</button>
      </form>
    </section>`;
  const updateQty = async (sku, quantity) => {
    try {
      await api.patch(`/api/cart/items/${encodeURIComponent(sku)}`, { quantity });
      render();
    } catch (e) { toast(errorText(e), true); }
  };
  app.querySelectorAll('[data-inc]').forEach((btn) => btn.addEventListener('click', () => {
    const item = cart.items.find((i) => i.sku === btn.dataset.inc);
    updateQty(item.sku, item.quantity + 1);
  }));
  app.querySelectorAll('[data-dec]').forEach((btn) => btn.addEventListener('click', () => {
    const item = cart.items.find((i) => i.sku === btn.dataset.dec);
    updateQty(item.sku, item.quantity - 1);
  }));
  app.querySelectorAll('[data-remove]').forEach((btn) => btn.addEventListener('click', async () => {
    try {
      await api.delete(`/api/cart/items/${encodeURIComponent(btn.dataset.remove)}`);
      toast('Removed from cart');
      render();
    } catch (e) { toast(errorText(e), true); }
  }));
  const couponForm = document.getElementById('coupon-form');
  if (couponForm) couponForm.addEventListener('submit', async (event) => {
    event.preventDefault();
    const code = String(new FormData(couponForm).get('code') || '');
    try {
      await api.post('/api/cart/coupon', { code });
      toast(`Coupon ${code.toUpperCase()} applied`);
      render();
    } catch (e) { toast(errorText(e), true); }
  });
  const removeCoupon = document.getElementById('remove-coupon');
  if (removeCoupon) removeCoupon.addEventListener('click', async () => {
    try { await api.delete('/api/cart/coupon'); render(); }
    catch (e) { toast(errorText(e), true); }
  });
  document.getElementById('checkout-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const payload = Object.fromEntries(new FormData(event.target).entries());
    const button = event.target.querySelector('button[type=submit]');
    button.disabled = true;
    try {
      const { order } = await api.post('/api/checkout', payload);
      toast(`Order placed — ${order.totals.formatted.total} (mock payment)`);
      refreshBell();
      view = 'orders';
      render();
    } catch (e) { toast(errorText(e), true); button.disabled = false; }
  });
}

function orderCard(order, admin = false) {
  const next = {
    paid: [['shipped', 'Mark shipped'], ['cancelled', 'Cancel order']],
    fulfilled: [['shipped', 'Mark shipped'], ['cancelled', 'Cancel order']],
    shipped: [['delivered', 'Mark delivered']],
  }[order.status] || [];
  return `<article class="card">
    <div class="row spread">
      <strong>Order ${esc(order.id.slice(0, 8))}…</strong>${statusBadge(order.status)}
    </div>
    <p class="muted">${esc(new Date(order.created_at).toLocaleString())}
      ${admin ? `· ${esc(order.customer_email)}` : ''}
      · ship to ${esc(order.shipping_address.name)}, ${esc(order.shipping_address.city)}</p>
    <table><tbody>${order.lines.map((line) => `<tr>
      <td>${esc(line.name)} <small class="muted">(${esc(line.sku)})</small></td>
      <td>× ${line.quantity}</td><td>${esc(line.line_total_formatted)}</td>
    </tr>`).join('')}</tbody></table>
    <div style="margin-top:.6rem">${totalsTable(order.totals)}</div>
    <p class="muted"><small>${order.events.map((e) =>
      `${esc(e.to_status || e.kind)} ${esc(new Date(e.at).toLocaleString())}`).join(' → ')}
    </small></p>
    <div class="row">
      ${admin ? next.map(([status, label]) => `
        <button class="btn btn-ghost btn-small" data-order-status="${esc(status)}"
          data-order="${esc(order.id)}">${label}</button>`).join('')
      : order.status === 'paid'
        ? `<button class="btn btn-ghost btn-small" data-cancel-order="${esc(order.id)}">
             Cancel order</button>` : ''}
    </div>
  </article>`;
}

async function renderOrders() {
  const { orders } = await api.get('/api/orders');
  app.innerHTML = `<h2>My orders</h2>
    ${orders.length ? orders.map((o) => orderCard(o)).join('')
      : '<section class="card"><p class="muted">No orders yet.</p></section>'}`;
  app.querySelectorAll('[data-cancel-order]').forEach((btn) =>
    btn.addEventListener('click', async () => {
      if (!confirm('Cancel this order? Stock will be restored.')) return;
      try {
        await api.post(`/api/orders/${btn.dataset.cancelOrder}/cancel`, {});
        toast('Order cancelled');
        render();
      } catch (e) { toast(errorText(e), true); }
    }));
}

function productForm(product) {
  const v = product?.variants[0] || { sku: '', name: '', price: '', stock: 0 };
  return `<form id="product-form">
    <label class="field"><span>Name</span>
      <input name="name" required maxlength="120" value="${esc(product?.name || '')}" /></label>
    <label class="field"><span>Description</span>
      <input name="description" maxlength="1000"
        value="${esc(product?.description || '')}" /></label>
    <label class="field"><span>Category</span>
      <input name="category" maxlength="60" value="${esc(product?.category || 'General')}" /></label>
    <div class="row">
      <label class="field" style="flex:2"><span>SKU</span>
        <input name="sku" required maxlength="64" value="${esc(v.sku)}" /></label>
      <label class="field" style="flex:2"><span>Variant name</span>
        <input name="variant_name" maxlength="80" value="${esc(v.name)}" /></label>
      <label class="field" style="flex:1"><span>Price (USD)</span>
        <input name="price" required type="number" min="0" step="0.01"
          value="${esc(v.price)}" /></label>
      <label class="field" style="flex:1"><span>Stock</span>
        <input name="stock" required type="number" min="0" step="1"
          value="${esc(v.stock)}" /></label>
    </div>
    ${product && product.variants.length > 1
      ? `<p class="muted">This product has ${product.variants.length} variants; editing
         here replaces them with the single variant above. Use the API for multi-variant
         edits.</p>` : ''}
    <label class="row" style="margin-bottom:.9rem">
      <input name="active" type="checkbox" style="width:auto"
        ${!product || product.active ? 'checked' : ''} /> Active (visible in shop)</label>
    <div class="row">
      <button class="btn" type="submit">${product ? 'Save product' : 'Create product'}</button>
      ${product ? '<button class="btn btn-ghost" type="button" id="cancel-edit">Cancel</button>' : ''}
    </div>
  </form>`;
}

async function renderAdmin() {
  const [{ products }, { orders }] = await Promise.all([
    api.get('/api/admin/products'),
    api.get('/api/admin/orders'),
  ]);
  app.innerHTML = `
    <h2>Admin</h2>
    <section class="card"><h3>${editingProduct ? 'Edit product' : 'New product'}</h3>
      ${productForm(editingProduct)}</section>
    <section class="card"><h3>Products (${products.length})</h3>
      <table><thead><tr><th>Name</th><th>Category</th><th>Variants</th>
        <th>Stock</th><th>Active</th><th>Actions</th></tr></thead>
      <tbody>${products.map((p) => `<tr>
        <td>${esc(p.name)}</td><td class="muted">${esc(p.category)}</td>
        <td class="muted">${p.variants.map((v) =>
          `${esc(v.sku)} ${esc(v.price_formatted)}`).join('<br />')}</td>
        <td>${p.total_stock}</td>
        <td>${p.active ? '<span class="badge badge-ok">active</span>'
          : '<span class="badge badge-danger">hidden</span>'}</td>
        <td><div class="row">
          <button class="btn btn-ghost btn-small" data-edit="${esc(p.id)}">Edit</button>
          <button class="btn btn-ghost btn-small" data-delete-product="${esc(p.id)}">
            Delete</button>
        </div></td>
      </tr>`).join('')}</tbody></table>
    </section>
    <h3>Orders (${orders.length})</h3>
    ${orders.length ? orders.map((o) => orderCard(o, true)).join('')
      : '<section class="card"><p class="muted">No orders yet.</p></section>'}`;
  document.getElementById('product-form').addEventListener('submit', async (event) => {
    event.preventDefault();
    const form = new FormData(event.target);
    const payload = {
      name: String(form.get('name')), description: String(form.get('description') || ''),
      category: String(form.get('category') || 'General'),
      active: form.get('active') === 'on',
      variants: [{
        sku: String(form.get('sku')), name: String(form.get('variant_name') || ''),
        price: Number(form.get('price')), stock: Number(form.get('stock')),
      }],
    };
    try {
      if (editingProduct) {
        await api.patch(`/api/admin/products/${editingProduct.id}`, payload);
        toast('Product updated');
      } else {
        await api.post('/api/admin/products', payload);
        toast('Product created');
      }
      editingProduct = null;
      render();
    } catch (e) { toast(errorText(e), true); }
  });
  const cancelEdit = document.getElementById('cancel-edit');
  if (cancelEdit) cancelEdit.addEventListener('click', () => {
    editingProduct = null; render();
  });
  app.querySelectorAll('[data-edit]').forEach((btn) => btn.addEventListener('click', () => {
    editingProduct = products.find((p) => p.id === btn.dataset.edit);
    render();
    window.scrollTo({ top: 0, behavior: 'smooth' });
  }));
  app.querySelectorAll('[data-delete-product]').forEach((btn) =>
    btn.addEventListener('click', async () => {
      if (!confirm('Delete this product from the catalog?')) return;
      try {
        await api.delete(`/api/admin/products/${btn.dataset.deleteProduct}`);
        toast('Product deleted');
        if (editingProduct?.id === btn.dataset.deleteProduct) editingProduct = null;
        render();
      } catch (e) { toast(errorText(e), true); }
    }));
  app.querySelectorAll('[data-order-status]').forEach((btn) =>
    btn.addEventListener('click', async () => {
      try {
        const { order } = await api.patch(`/api/admin/orders/${btn.dataset.order}`,
          { status: btn.dataset.orderStatus });
        toast(`Order is now ${order.status}`);
        render();
      } catch (e) { toast(errorText(e), true); }
    }));
}

async function render() {
  nav();
  app.innerHTML = '<p class="muted">Loading…</p>';
  try {
    if (view === 'cart' && profile) await renderCart();
    else if (view === 'orders' && profile) await renderOrders();
    else if (view === 'admin' && profile?.role === 'admin') await renderAdmin();
    else { view = 'shop'; nav(); await renderShop(); }
  } catch (e) {
    app.innerHTML = `<section class="card"><p>${esc(errorText(e))}</p></section>`;
  }
}

boot({
  hero: `<h1>Shop the <span class="gradient-text">Spanstack store</span></h1>
    <p class="muted">Catalog, cart, coupons, exact checkout totals and order tracking —
    built with spanstack-commerce and spanstack-money.</p>
    <p class="muted">Demo: <code>SPANSTACK_SEED_DEMO=1 python3 run.py</code>, then sign in
    as <code>customer@demo.local</code> or <code>admin@demo.local</code> /
    <code>demo-password-123</code>. Coupon: <code>WELCOME10</code>.</p>`,
  render: async (me) => { profile = me; await render(); },
  renderGuest: async (auth) => { profile = null; showAuth = auth; view = 'shop'; await render(); },
});
