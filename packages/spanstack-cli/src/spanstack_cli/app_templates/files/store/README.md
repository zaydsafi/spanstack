# __APP_TITLE__

A ready-made **e-commerce storefront** built entirely with the
Spanstack framework: public catalog with search/categories, per-user
cart with coupons, checkout with exact Money totals and inventory
reservation (no oversell), customer order history, and admin
product/order management. Domain logic is real spanstack-commerce
(Catalog/Cart/Coupon/Inventory/checkout/orders) with spanstack-money
pricing. No build step, no npm install — the framework and the
`@spanstack/client|auth|i18n` SDKs are vendored next to the app.

## Run

```bash
SPANSTACK_SEED_DEMO=1 python3 run.py   # with demo catalog + accounts
python3 run.py                         # clean install (empty catalog)
```

Then open http://127.0.0.1:8000/ (`HOST`/`PORT` env vars override).
Requires Python 3.11+; nothing to install.

### Demo accounts (seed mode only)

| Email | Password | Role |
| --- | --- | --- |
| `admin@demo.local` | `demo-password-123` | admin (products + orders) |
| `customer@demo.local` | `demo-password-123` | customer |

Seed mode also creates a 6-product catalog (some multi-variant) and
the coupon **`WELCOME10`** (10% off).

## Features

- **Public catalog** — guests can browse, search (`?q=`) and filter
  by category; product detail with variants (SKU, price, stock).
- **Cart** — per-user, persisted; add/update/remove lines with stock
  caps, price snapshots, coupon apply/remove, live totals preview.
- **Checkout** — exact totals via spanstack-commerce `checkout`
  (subtotal, discount, shipping, tax, total — Decimal Money math,
  formatted with `format_money`). Flat $5 shipping, free over $75,
  10% sales tax (constants at the top of `app/controllers/main.py`). Inventory
  is reserved and committed through spanstack-commerce `Inventory`;
  insufficient stock fails with 409 instead of overselling. Coupon
  redemption is counted only when the order is placed.
- **Orders** — customers see only their own orders (others get 404),
  can cancel a paid order (stock is restored); admins move orders
  paid → shipped → delivered or cancel them, following the commerce
  order state machine (illegal transitions get 409).
- **Admin** — product create/update/delete (name, description,
  category, active flag, variants with SKU/price/stock), all-orders
  list with status filter. Customers get 403 on admin routes.
- **Mock payment** — checkout marks the order `paid` without charging
  a card; wire a real gateway (spanstack-payments) before selling.
- **i18n shell** — language switcher (en/es/ar/fa starter strings)
  with RTL support.

## API summary

All responses use the `{success, data}` envelope; send
`Authorization: Bearer <access_token>` for authenticated routes.

| Method & path | Who | What |
| --- | --- | --- |
| `GET /api/health` | public | health + template id |
| `POST /api/auth/register` · `/login` · `/refresh` · `/logout` | public/auth | auth |
| `GET/PATCH /api/me` | auth | profile |
| `GET /api/notifications` · `POST /api/notifications/{id}/read` · `/read-all` | auth | notifications |
| `GET /api/products?q=&category=` | public | catalog search/filter |
| `GET /api/products/{id}` · `GET /api/categories` | public | product detail / categories |
| `GET /api/cart` | auth | my cart + totals preview |
| `POST /api/cart/items` | auth | add `{sku, quantity}` |
| `PATCH/DELETE /api/cart/items/{sku}` | auth | set quantity (0 removes) / remove |
| `POST/DELETE /api/cart/coupon` | auth | apply / remove coupon |
| `POST /api/checkout` | auth | place order `{name, address, city, postal_code}` |
| `GET /api/orders` · `GET /api/orders/{id}` | auth | my orders (isolated) |
| `POST /api/orders/{id}/cancel` | auth | cancel my paid order (restocks) |
| `GET/POST /api/admin/products` | admin | list (incl. inactive) / create |
| `PATCH/DELETE /api/admin/products/{id}` | admin | update (incl. variants/stock) / delete |
| `GET /api/admin/orders?status=` | admin | all orders |
| `PATCH /api/admin/orders/{id}` | admin | transition `{status: shipped\|delivered\|cancelled\|fulfilled}` |

## Tests

```bash
pip install pytest
python3 -m pytest tests -q
```

The suite covers health/home-view/SDK serving, auth, guest catalog,
cart + coupon + checkout exact totals, no-oversell, order isolation,
cancellation restock, admin CRUD/role denial, the order lifecycle
and the seeded demo data.

## Customize

- **MVC layout:** `app/models/` (Profile/Notification records),
  `app/views/` (.spans layout + home), `app/controllers/main.py`
  (routes/logic), `app/support/common.py` (shared shell),
  `public/` (css/js assets); `routes.py` builds the app and
  `run.py` serves it.
- `app/controllers/main.py` — your routes and logic; tax/shipping constants
  and the seed catalog are at the top/bottom. `app/support/common.py` is
  the shared shell: auth, profiles, notifications and the SQLite
  JSON document store.
- `public/js/main.js` — shop/cart/orders/admin views;
  `public/js/shared.js` + `public/css/styles.css` are the shell (nav,
  auth form, toasts, language switcher). Escape user data with
  `esc()` from shared.js.
- `vendor/` — vendored Spanstack packages, copied at generation time.
  Treat as read-only; regenerate the app (or copy newer package
  sources in) to upgrade the framework. `sdk/` holds the JS SDKs.
- Configuration via environment: see `.env.example`
  (`DATABASE_URL`, `SPANSTACK_AUTH_SECRET`, `SPANSTACK_ENV`,
  `SPANSTACK_SEED_DEMO`). Set a real `SPANSTACK_AUTH_SECRET` in
  production so tokens survive restarts.
- **Real payments:** checkout currently marks orders paid as a mock.
  Integrate spanstack-payments (or another gateway) and only mark
  orders paid from a verified payment/webhook.

## Limits (read before shipping)

- **Mock payment only** — no card is collected or charged.
- **Demo-grade bootstrap:** the first profile created in a fresh
  install automatically receives the `admin` role so the store is
  manageable without seed data. Register your admin account first, or
  seed demo data and remove it before going live.
- **Single process:** data lives in one SQLite file (auth tables +
  JSON document store); inventory reservations are coordinated
  in-process. Fine for a starter/small shop; move to ORM models + a
  server database when you outgrow it.
- One currency (USD), one flat tax rate and one shipping method out
  of the box — all are single constants to change.
- Starter translations cover the shell only; template content strings
  are English — extend `MESSAGES` in `public/js/shared.js`.
