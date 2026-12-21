# Inventory (`spanstack-inventory`)

Status: **TESTED** (0.24.0-alpha). Package README is the source; mirrored here.

Inventory domain core for Spanstack: warehouses, products/SKUs, stock
levels per warehouse, a movement ledger (receive / issue / adjust /
transfer), batches with expiry and FEFO picking suggestions, low-stock
alerts, FIFO and weighted-average valuation, and stocktake reconciliation.
Stdlib only; no network, no persistence. A plain `InventoryService` class
holds all state, so an MVC controller can wrap it directly.

Global-first: no locale or timezone defaults. The service is constructed
with an explicit 3-letter `currency` for costs/valuation, quantities and
money are exact `Decimal` (floats rejected; fractional quantities allowed),
and "today" for expiry checks comes from an injected clock. Products and
warehouses can be referenced by id, SKU or warehouse code.

```python
from datetime import UTC, datetime
from spanstack_inventory import InventoryService

svc = InventoryService("USD", clock=lambda: datetime.now(UTC))
main = svc.add_warehouse("MAIN", "Main warehouse")
east = svc.add_warehouse("EAST", "East warehouse")
widget = svc.add_product("WIDGET-1", "Widget", reorder_point="5")

svc.receive(widget.id, main.id, 10, "2.00", lot_code="L1", expiry_date=...)
svc.receive(widget.id, main.id, 10, "3.00")
result = svc.issue(widget.id, main.id, 15)
result.cost_of_goods  # Decimal("35.00") FIFO
svc.transfer(widget.id, main.id, east.id, 2)
svc.stock_level(widget.id)  # Decimal("5") across warehouses
svc.fefo_pick(widget.id, main.id, 3)  # earliest-expiry batches first
svc.low_stock_alerts()  # at/below reorder point
svc.valuation("fifo").total_value
svc.valuation("weighted_average").total_value
svc.stocktake({(widget.id, main.id): 4}, apply=True)
```

## Pieces

- Movements: `receive` (optional lot/expiry creates or tops up a batch),
  `issue` (FIFO cost of goods; optionally from one specific batch),
  `adjust` to a counted quantity, and `transfer` between warehouses
  (preserves FIFO cost, lot code and expiry; two ledger entries share a
  `transfer_id`). Every change is in `list_movements(...)`.
- No negative stock by default: an over-issue/transfer raises
  `InsufficientStockError` and changes nothing. `allow_negative=True`
  permits levels below zero; shortfall cost falls back to the last average
  cost (else 0) and negative levels value at zero.
- Batches: `list_batches` is FEFO-ordered (earliest expiry first, no-expiry
  last). `fefo_pick(product, warehouse, qty)` suggests batch quantities,
  skipping expired batches unless `include_expired=True`, and reports a
  `shortfall` instead of raising. `expired_batches()` /
  `expiring_batches(within_days)` support expiry management.
- Valuation: `valuation("fifo")` sums remaining cost layers;
  `valuation("weighted_average")` uses the moving average cost per
  product/warehouse. Both return per-line quantity/unit cost/value plus a
  total, filterable by warehouse/product, rounded half-up.
- Stocktake: `stocktake(counts, apply=False)` reconciles counted vs
  expected with variance quantity and value; `apply=True` adjusts stock to
  the counts. Counts accept a `{(product, warehouse): counted}` mapping or
  row dicts.
- Low stock: products with a reorder point above zero alert when the total
  (or a given warehouse's) level is at or below it.

## Honest limits

- In-memory, single-process domain core: no database, no multi-process
  coordination, no auth/permissions, no barcode/serial-number tracking, no
  purchase/sales orders, no reservations/allocations, no landed-cost or
  multi-currency costing (one currency per service instance).
- FEFO is a suggestion only — `issue()` without `batch_id` consumes FIFO
  cost layers, which may differ from FEFO order when a later receipt
  expires sooner; pass the suggested `batch_id` to issue by batch.
- Weighted-average cost is a moving average per product/warehouse; there is
  no period-end revaluation, LIFO, or standard-cost variance accounting.
- IDs are process-local sequences (`product-1`, …); hosts that persist must
  map or replace them.
