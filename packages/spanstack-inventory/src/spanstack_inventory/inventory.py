"""In-memory inventory domain core: warehouses, SKUs, stock, valuation.

Global-first: no locale/timezone defaults. The service is constructed with
an explicit 3-letter ``currency`` for costs/valuation, quantities and money
are exact ``Decimal`` (floats rejected), expiry/"today" comes from an
injected clock, and dates are plain calendar dates.

A plain service class (:class:`InventoryService`) holds all state so an MVC
controller can wrap it directly; there is no persistence or network here.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from enum import StrEnum
from typing import Any

from .errors import (
    DuplicateError,
    InsufficientStockError,
    NotFoundError,
    ValidationError,
)

_CURRENCY_RE = re.compile(r"^[A-Za-z]{3}$")
ZERO = Decimal(0)


def _decimal(value: Decimal | int | str, name: str) -> Decimal:
    if isinstance(value, (float, bool)):
        raise ValidationError(f"{name} must be Decimal/int/str, not float")
    try:
        result = Decimal(str(value))
    except InvalidOperation as exc:
        raise ValidationError(f"invalid {name}: {value!r}") from exc
    if not result.is_finite():
        raise ValidationError(f"{name} must be finite")
    return result


def _currency(value: str) -> str:
    if not value or not _CURRENCY_RE.match(str(value).strip()):
        raise ValidationError("currency must be an explicit 3-letter code")
    return str(value).strip().upper()


class MovementKind(StrEnum):
    RECEIVE = "receive"
    ISSUE = "issue"
    ADJUST = "adjust"
    TRANSFER_IN = "transfer_in"
    TRANSFER_OUT = "transfer_out"


class ValuationMethod(StrEnum):
    FIFO = "fifo"
    WEIGHTED_AVERAGE = "weighted_average"


@dataclass
class Warehouse:
    id: str
    code: str
    name: str
    address: str = ""


@dataclass
class Product:
    id: str
    sku: str
    name: str
    unit: str = "unit"
    reorder_point: Decimal = ZERO


@dataclass
class Batch:
    """A lot of a product in one warehouse, optionally with an expiry date."""

    id: str
    product_id: str
    warehouse_id: str
    lot_code: str
    expiry_date: date | None
    quantity: Decimal  # remaining in this batch
    unit_cost: Decimal


@dataclass
class _Layer:
    """A FIFO cost layer (also references its batch, if any)."""

    quantity: Decimal
    unit_cost: Decimal
    batch_id: str | None
    seq: int


@dataclass
class Movement:
    id: str
    kind: MovementKind
    product_id: str
    warehouse_id: str
    quantity_delta: Decimal  # signed: + into the warehouse, - out of it
    unit_cost: Decimal
    at: datetime
    batch_id: str | None = None
    reason: str = ""
    reference: str = ""
    transfer_id: str | None = None


@dataclass(frozen=True)
class StockLevel:
    product_id: str
    sku: str
    warehouse_id: str
    quantity: Decimal


@dataclass(frozen=True)
class IssueResult:
    product_id: str
    warehouse_id: str
    quantity: Decimal
    cost_of_goods: Decimal  # FIFO cost of the issued quantity
    movements: tuple[Movement, ...]


@dataclass(frozen=True)
class TransferResult:
    transfer_id: str
    product_id: str
    from_warehouse_id: str
    to_warehouse_id: str
    quantity: Decimal
    movements: tuple[Movement, ...]


@dataclass(frozen=True)
class PickSuggestion:
    batch_id: str
    lot_code: str
    expiry_date: date | None
    quantity: Decimal


@dataclass(frozen=True)
class PickPlan:
    product_id: str
    warehouse_id: str
    requested: Decimal
    allocated: Decimal
    shortfall: Decimal
    suggestions: tuple[PickSuggestion, ...]


@dataclass(frozen=True)
class LowStockAlert:
    product_id: str
    sku: str
    warehouse_id: str | None  # None = across all warehouses
    quantity: Decimal
    reorder_point: Decimal
    shortfall: Decimal


@dataclass(frozen=True)
class ValuationLine:
    product_id: str
    sku: str
    warehouse_id: str
    quantity: Decimal
    unit_cost: Decimal
    value: Decimal


@dataclass(frozen=True)
class ValuationReport:
    method: ValuationMethod
    currency: str
    total_value: Decimal
    lines: tuple[ValuationLine, ...]


@dataclass(frozen=True)
class StocktakeLine:
    product_id: str
    sku: str
    warehouse_id: str
    expected: Decimal
    counted: Decimal
    variance: Decimal  # counted - expected
    variance_value: Decimal


@dataclass(frozen=True)
class StocktakeReport:
    currency: str
    applied: bool
    total_variance_value: Decimal
    lines: tuple[StocktakeLine, ...]


class InventoryService:
    """Warehouses, products/SKUs, movements, batches, valuation, stocktake.

    ``currency`` is required (costs/valuation are never locale-defaulted).
    ``allow_negative`` permits issuing below zero (levels go negative and
    FIFO cost falls back to the last known cost, else 0); by default an
    over-issue/transfer raises :class:`InsufficientStockError` and changes
    nothing. ``clock`` returns a timezone-aware datetime.
    """

    def __init__(
        self,
        currency: str,
        *,
        clock: Callable[[], datetime] | None = None,
        allow_negative: bool = False,
        decimal_places: int = 2,
    ) -> None:
        if decimal_places < 0:
            raise ValidationError("decimal_places must be >= 0")
        self.currency = _currency(currency)
        self.allow_negative = allow_negative
        self.decimal_places = decimal_places
        self._clock = clock or (lambda: datetime.now(UTC))
        self._warehouses: dict[str, Warehouse] = {}
        self._products: dict[str, Product] = {}
        self._batches: dict[str, Batch] = {}
        self._levels: dict[tuple[str, str], Decimal] = {}
        self._layers: dict[tuple[str, str], list[_Layer]] = {}
        self._avg_cost: dict[tuple[str, str], Decimal] = {}
        self._movements: list[Movement] = []
        self._seq = 0

    # -- helpers ---------------------------------------------------------
    def _id(self, kind: str) -> str:
        self._seq += 1
        return f"{kind}-{self._seq}"

    def _now(self) -> datetime:
        now = self._clock()
        if now.tzinfo is None:
            raise ValidationError("clock must return a timezone-aware datetime")
        return now

    def today(self) -> date:
        return self._now().date()

    def _money(self, amount: Decimal) -> Decimal:
        quantum = Decimal(1).scaleb(-self.decimal_places)
        return amount.quantize(quantum, rounding=ROUND_HALF_UP)

    @staticmethod
    def _quantity(value: Decimal | int | str, *, positive: bool = True) -> Decimal:
        quantity = _decimal(value, "quantity")
        if positive and quantity <= 0:
            raise ValidationError("quantity must be positive")
        if not positive and quantity < 0:
            raise ValidationError("quantity must not be negative")
        return quantity

    @staticmethod
    def _cost(value: Decimal | int | str) -> Decimal:
        cost = _decimal(value, "unit_cost")
        if cost < 0:
            raise ValidationError("unit_cost must not be negative")
        return cost

    # -- warehouses / products ------------------------------------------
    def add_warehouse(self, code: str, name: str, *, address: str = "") -> Warehouse:
        clean_code = str(code).strip().upper()
        if not clean_code or not str(name).strip():
            raise ValidationError("warehouse code and name must not be empty")
        if any(w.code == clean_code for w in self._warehouses.values()):
            raise DuplicateError(f"warehouse code already exists: {clean_code}")
        warehouse = Warehouse(
            id=self._id("warehouse"), code=clean_code, name=str(name).strip(), address=address
        )
        self._warehouses[warehouse.id] = warehouse
        return warehouse

    def get_warehouse(self, warehouse_id: str) -> Warehouse:
        # Accept either the id or the (unique) code.
        if warehouse_id in self._warehouses:
            return self._warehouses[warehouse_id]
        for warehouse in self._warehouses.values():
            if warehouse.code == str(warehouse_id).strip().upper():
                return warehouse
        raise NotFoundError(f"unknown warehouse: {warehouse_id}")

    def list_warehouses(self) -> list[Warehouse]:
        return list(self._warehouses.values())

    def add_product(
        self,
        sku: str,
        name: str,
        *,
        unit: str = "unit",
        reorder_point: Decimal | int | str = ZERO,
    ) -> Product:
        clean_sku = str(sku).strip().upper()
        if not clean_sku or not str(name).strip():
            raise ValidationError("product sku and name must not be empty")
        point = _decimal(reorder_point, "reorder_point")
        if point < 0:
            raise ValidationError("reorder_point must not be negative")
        if any(p.sku == clean_sku for p in self._products.values()):
            raise DuplicateError(f"SKU already exists: {clean_sku}")
        product = Product(
            id=self._id("product"),
            sku=clean_sku,
            name=str(name).strip(),
            unit=unit,
            reorder_point=point,
        )
        self._products[product.id] = product
        return product

    def get_product(self, product_id: str) -> Product:
        # Accept either the id or the (unique) SKU.
        if product_id in self._products:
            return self._products[product_id]
        for product in self._products.values():
            if product.sku == str(product_id).strip().upper():
                return product
        raise NotFoundError(f"unknown product: {product_id}")

    def set_reorder_point(self, product_id: str, reorder_point: Decimal | int | str) -> Product:
        product = self.get_product(product_id)
        point = _decimal(reorder_point, "reorder_point")
        if point < 0:
            raise ValidationError("reorder_point must not be negative")
        product.reorder_point = point
        return product

    def list_products(self) -> list[Product]:
        return list(self._products.values())

    # -- stock core ------------------------------------------------------
    def _key(self, product_id: str, warehouse_id: str) -> tuple[str, str]:
        return (self.get_product(product_id).id, self.get_warehouse(warehouse_id).id)

    def stock_level(self, product_id: str, warehouse_id: str | None = None) -> Decimal:
        product = self.get_product(product_id)
        if warehouse_id is not None:
            key = (product.id, self.get_warehouse(warehouse_id).id)
            return self._levels.get(key, ZERO)
        return sum((qty for (pid, _), qty in self._levels.items() if pid == product.id), ZERO)

    def stock_levels(
        self, *, warehouse_id: str | None = None, product_id: str | None = None
    ) -> list[StockLevel]:
        wanted_warehouse = self.get_warehouse(warehouse_id).id if warehouse_id else None
        wanted_product = self.get_product(product_id).id if product_id else None
        result = []
        for (pid, wid), quantity in sorted(self._levels.items()):
            if wanted_warehouse and wid != wanted_warehouse:
                continue
            if wanted_product and pid != wanted_product:
                continue
            result.append(
                StockLevel(
                    product_id=pid,
                    sku=self._products[pid].sku,
                    warehouse_id=wid,
                    quantity=quantity,
                )
            )
        return result

    def _record(self, movement: Movement) -> Movement:
        self._movements.append(movement)
        return movement

    def _add_stock(
        self,
        key: tuple[str, str],
        quantity: Decimal,
        unit_cost: Decimal,
        batch: Batch | None,
    ) -> None:
        """Increase level/layers/average/batch for an inbound quantity."""
        before = self._levels.get(key, ZERO)
        after = before + quantity
        self._levels[key] = after
        self._seq += 1
        self._layers.setdefault(key, []).append(
            _Layer(
                quantity=quantity,
                unit_cost=unit_cost,
                batch_id=batch.id if batch else None,
                seq=self._seq,
            )
        )
        if after > 0:
            previous_avg = self._avg_cost.get(key, ZERO)
            base = before if before > 0 else ZERO
            self._avg_cost[key] = (base * previous_avg + quantity * unit_cost) / after
        if batch is not None:
            batch.quantity += quantity

    def _find_or_create_batch(
        self,
        product_id: str,
        warehouse_id: str,
        lot_code: str,
        expiry_date: date | None,
        unit_cost: Decimal,
    ) -> Batch:
        for batch in self._batches.values():
            if (
                batch.product_id == product_id
                and batch.warehouse_id == warehouse_id
                and batch.lot_code == lot_code
                and batch.expiry_date == expiry_date
            ):
                return batch
        batch = Batch(
            id=self._id("batch"),
            product_id=product_id,
            warehouse_id=warehouse_id,
            lot_code=lot_code,
            expiry_date=expiry_date,
            quantity=ZERO,
            unit_cost=unit_cost,
        )
        self._batches[batch.id] = batch
        return batch

    def _consume_layers(
        self, key: tuple[str, str], quantity: Decimal, batch_id: str | None = None
    ) -> list[tuple[Decimal, Decimal, str | None]]:
        """Consume FIFO layers; returns (qty, unit_cost, batch_id) pieces.

        With ``batch_id`` only that batch's layers are consumed. Caller must
        have checked availability (unless negative stock is allowed, in
        which case any shortfall is costed at the last known cost).
        """
        layers = self._layers.setdefault(key, [])
        remaining = quantity
        pieces: list[tuple[Decimal, Decimal, str | None]] = []
        for layer in list(layers):
            if remaining <= 0:
                break
            if batch_id is not None and layer.batch_id != batch_id:
                continue
            take = min(layer.quantity, remaining)
            if take <= 0:
                continue
            layer.quantity -= take
            remaining -= take
            pieces.append((take, layer.unit_cost, layer.batch_id))
            if layer.batch_id and layer.batch_id in self._batches:
                self._batches[layer.batch_id].quantity -= take
        self._layers[key] = [layer for layer in layers if layer.quantity > 0]
        if remaining > 0:  # only reachable with allow_negative
            fallback = self._avg_cost.get(key, ZERO)
            pieces.append((remaining, fallback, batch_id))
            if batch_id and batch_id in self._batches:
                self._batches[batch_id].quantity -= remaining
        return pieces

    def _check_available(
        self, key: tuple[str, str], quantity: Decimal, batch_id: str | None = None
    ) -> None:
        if self.allow_negative:
            return
        if batch_id is not None:
            available = self._batches[batch_id].quantity
            scope = f"batch {self._batches[batch_id].lot_code}"
        else:
            available = self._levels.get(key, ZERO)
            scope = "warehouse"
        if quantity > available:
            raise InsufficientStockError(
                f"insufficient stock in {scope}: have {available}, need {quantity}"
            )

    # -- movements -------------------------------------------------------
    def receive(
        self,
        product_id: str,
        warehouse_id: str,
        quantity: Decimal | int | str,
        unit_cost: Decimal | int | str,
        *,
        lot_code: str | None = None,
        expiry_date: date | None = None,
        reason: str = "",
        reference: str = "",
    ) -> Movement:
        key = self._key(product_id, warehouse_id)
        qty = self._quantity(quantity)
        cost = self._cost(unit_cost)
        batch: Batch | None = None
        if lot_code is not None or expiry_date is not None:
            batch = self._find_or_create_batch(
                key[0], key[1], str(lot_code or ""), expiry_date, cost
            )
        self._add_stock(key, qty, cost, batch)
        return self._record(
            Movement(
                id=self._id("movement"),
                kind=MovementKind.RECEIVE,
                product_id=key[0],
                warehouse_id=key[1],
                quantity_delta=qty,
                unit_cost=cost,
                at=self._now(),
                batch_id=batch.id if batch else None,
                reason=reason,
                reference=reference,
            )
        )

    def issue(
        self,
        product_id: str,
        warehouse_id: str,
        quantity: Decimal | int | str,
        *,
        batch_id: str | None = None,
        reason: str = "",
        reference: str = "",
    ) -> IssueResult:
        key = self._key(product_id, warehouse_id)
        qty = self._quantity(quantity)
        if batch_id is not None:
            batch = self.get_batch(batch_id)
            if batch.product_id != key[0] or batch.warehouse_id != key[1]:
                raise ValidationError("batch does not belong to this product/warehouse")
        self._check_available(key, qty, batch_id)
        pieces = self._consume_layers(key, qty, batch_id)
        self._levels[key] = self._levels.get(key, ZERO) - qty
        cost_of_goods = self._money(sum((q * c for q, c, _ in pieces), ZERO))
        movements = tuple(
            self._record(
                Movement(
                    id=self._id("movement"),
                    kind=MovementKind.ISSUE,
                    product_id=key[0],
                    warehouse_id=key[1],
                    quantity_delta=-piece_qty,
                    unit_cost=piece_cost,
                    at=self._now(),
                    batch_id=piece_batch,
                    reason=reason,
                    reference=reference,
                )
            )
            for piece_qty, piece_cost, piece_batch in pieces
        )
        return IssueResult(
            product_id=key[0],
            warehouse_id=key[1],
            quantity=qty,
            cost_of_goods=cost_of_goods,
            movements=movements,
        )

    def adjust(
        self,
        product_id: str,
        warehouse_id: str,
        counted_quantity: Decimal | int | str,
        *,
        unit_cost: Decimal | int | str | None = None,
        reason: str = "",
        reference: str = "",
    ) -> Movement:
        """Set the level to a counted quantity; records the signed delta."""
        key = self._key(product_id, warehouse_id)
        counted = self._quantity(counted_quantity, positive=False)
        current = self._levels.get(key, ZERO)
        delta = counted - current
        if delta > 0:
            cost = self._cost(unit_cost) if unit_cost is not None else self._avg_cost.get(key, ZERO)
            self._add_stock(key, delta, cost, None)
        elif delta < 0:
            pieces = self._consume_layers(key, -delta)
            cost = pieces[0][1] if pieces else ZERO
            self._levels[key] = counted
        else:
            cost = self._avg_cost.get(key, ZERO)
        return self._record(
            Movement(
                id=self._id("movement"),
                kind=MovementKind.ADJUST,
                product_id=key[0],
                warehouse_id=key[1],
                quantity_delta=delta,
                unit_cost=cost,
                at=self._now(),
                reason=reason,
                reference=reference,
            )
        )

    def transfer(
        self,
        product_id: str,
        from_warehouse_id: str,
        to_warehouse_id: str,
        quantity: Decimal | int | str,
        *,
        reason: str = "",
        reference: str = "",
    ) -> TransferResult:
        """Move stock between warehouses, preserving FIFO cost and batches."""
        source = self._key(product_id, from_warehouse_id)
        dest = self._key(product_id, to_warehouse_id)
        if source[1] == dest[1]:
            raise ValidationError("source and destination warehouses must differ")
        qty = self._quantity(quantity)
        self._check_available(source, qty)
        pieces = self._consume_layers(source, qty)
        self._levels[source] = self._levels.get(source, ZERO) - qty
        transfer_id = self._id("transfer")
        movements: list[Movement] = []
        for piece_qty, piece_cost, piece_batch in pieces:
            movements.append(
                self._record(
                    Movement(
                        id=self._id("movement"),
                        kind=MovementKind.TRANSFER_OUT,
                        product_id=source[0],
                        warehouse_id=source[1],
                        quantity_delta=-piece_qty,
                        unit_cost=piece_cost,
                        at=self._now(),
                        batch_id=piece_batch,
                        reason=reason,
                        reference=reference,
                        transfer_id=transfer_id,
                    )
                )
            )
            dest_batch: Batch | None = None
            if piece_batch and piece_batch in self._batches:
                origin = self._batches[piece_batch]
                dest_batch = self._find_or_create_batch(
                    dest[0], dest[1], origin.lot_code, origin.expiry_date, piece_cost
                )
            self._add_stock(dest, piece_qty, piece_cost, dest_batch)
            movements.append(
                self._record(
                    Movement(
                        id=self._id("movement"),
                        kind=MovementKind.TRANSFER_IN,
                        product_id=dest[0],
                        warehouse_id=dest[1],
                        quantity_delta=piece_qty,
                        unit_cost=piece_cost,
                        at=self._now(),
                        batch_id=dest_batch.id if dest_batch else None,
                        reason=reason,
                        reference=reference,
                        transfer_id=transfer_id,
                    )
                )
            )
        return TransferResult(
            transfer_id=transfer_id,
            product_id=source[0],
            from_warehouse_id=source[1],
            to_warehouse_id=dest[1],
            quantity=qty,
            movements=tuple(movements),
        )

    def list_movements(
        self,
        *,
        product_id: str | None = None,
        warehouse_id: str | None = None,
        kind: MovementKind | str | None = None,
    ) -> list[Movement]:
        result = list(self._movements)
        if product_id is not None:
            pid = self.get_product(product_id).id
            result = [m for m in result if m.product_id == pid]
        if warehouse_id is not None:
            wid = self.get_warehouse(warehouse_id).id
            result = [m for m in result if m.warehouse_id == wid]
        if kind is not None:
            wanted = MovementKind(kind)
            result = [m for m in result if m.kind is wanted]
        return result

    # -- batches / FEFO --------------------------------------------------
    def get_batch(self, batch_id: str) -> Batch:
        try:
            return self._batches[batch_id]
        except KeyError as exc:
            raise NotFoundError(f"unknown batch: {batch_id}") from exc

    def list_batches(
        self,
        product_id: str,
        warehouse_id: str | None = None,
        *,
        include_empty: bool = False,
    ) -> list[Batch]:
        product = self.get_product(product_id)
        wanted = self.get_warehouse(warehouse_id).id if warehouse_id else None
        batches = [
            batch
            for batch in self._batches.values()
            if batch.product_id == product.id
            and (wanted is None or batch.warehouse_id == wanted)
            and (include_empty or batch.quantity > 0)
        ]
        # FEFO order: earliest expiry first, no-expiry batches last.
        return sorted(
            batches,
            key=lambda b: (b.expiry_date is None, b.expiry_date or date.max, b.id),
        )

    def fefo_pick(
        self,
        product_id: str,
        warehouse_id: str,
        quantity: Decimal | int | str,
        *,
        as_of: date | None = None,
        include_expired: bool = False,
    ) -> PickPlan:
        """Suggest which batches to pick (first-expiry-first-out).

        Expired batches are skipped unless ``include_expired``; unbatched
        stock is not suggested. A shortfall is reported, not raised.
        """
        key = self._key(product_id, warehouse_id)
        qty = self._quantity(quantity)
        when = as_of or self.today()
        remaining = qty
        suggestions: list[PickSuggestion] = []
        for batch in self.list_batches(key[0], key[1]):
            if remaining <= 0:
                break
            if not include_expired and batch.expiry_date is not None and batch.expiry_date < when:
                continue
            take = min(batch.quantity, remaining)
            suggestions.append(
                PickSuggestion(
                    batch_id=batch.id,
                    lot_code=batch.lot_code,
                    expiry_date=batch.expiry_date,
                    quantity=take,
                )
            )
            remaining -= take
        return PickPlan(
            product_id=key[0],
            warehouse_id=key[1],
            requested=qty,
            allocated=qty - remaining,
            shortfall=remaining,
            suggestions=tuple(suggestions),
        )

    def expired_batches(self, as_of: date | None = None) -> list[Batch]:
        when = as_of or self.today()
        return [
            batch
            for batch in self._batches.values()
            if batch.quantity > 0 and batch.expiry_date is not None and batch.expiry_date < when
        ]

    def expiring_batches(self, within_days: int, as_of: date | None = None) -> list[Batch]:
        if within_days < 0:
            raise ValidationError("within_days must be >= 0")
        when = as_of or self.today()
        return sorted(
            (
                batch
                for batch in self._batches.values()
                if batch.quantity > 0
                and batch.expiry_date is not None
                and when <= batch.expiry_date
                and (batch.expiry_date - when).days <= within_days
            ),
            key=lambda b: (b.expiry_date or date.max, b.id),
        )

    # -- alerts / valuation / stocktake ----------------------------------
    def low_stock_alerts(self, *, warehouse_id: str | None = None) -> list[LowStockAlert]:
        """Products at/below their reorder point (total, or per warehouse)."""
        alerts: list[LowStockAlert] = []
        for product in self._products.values():
            if product.reorder_point <= 0:
                continue
            if warehouse_id is not None:
                warehouse = self.get_warehouse(warehouse_id)
                quantity = self._levels.get((product.id, warehouse.id), ZERO)
                scope: str | None = warehouse.id
            else:
                quantity = self.stock_level(product.id)
                scope = None
            if quantity <= product.reorder_point:
                alerts.append(
                    LowStockAlert(
                        product_id=product.id,
                        sku=product.sku,
                        warehouse_id=scope,
                        quantity=quantity,
                        reorder_point=product.reorder_point,
                        shortfall=product.reorder_point - quantity,
                    )
                )
        return alerts

    def _fifo_value(self, key: tuple[str, str]) -> Decimal:
        return sum(
            (layer.quantity * layer.unit_cost for layer in self._layers.get(key, [])),
            ZERO,
        )

    def valuation(
        self,
        method: ValuationMethod | str = ValuationMethod.FIFO,
        *,
        warehouse_id: str | None = None,
        product_id: str | None = None,
    ) -> ValuationReport:
        """Stock value by FIFO layers or weighted-average cost.

        Negative levels (only with ``allow_negative``) value at zero here;
        the shortfall is visible via :meth:`stock_levels`.
        """
        chosen = ValuationMethod(method)
        lines: list[ValuationLine] = []
        for level in self.stock_levels(warehouse_id=warehouse_id, product_id=product_id):
            key = (level.product_id, level.warehouse_id)
            if level.quantity <= 0:
                value = ZERO
                unit_cost = self._avg_cost.get(key, ZERO)
            elif chosen is ValuationMethod.FIFO:
                value = self._fifo_value(key)
                unit_cost = value / level.quantity if level.quantity else ZERO
            else:
                unit_cost = self._avg_cost.get(key, ZERO)
                value = level.quantity * unit_cost
            lines.append(
                ValuationLine(
                    product_id=level.product_id,
                    sku=level.sku,
                    warehouse_id=level.warehouse_id,
                    quantity=level.quantity,
                    unit_cost=unit_cost,
                    value=self._money(value),
                )
            )
        total = sum((line.value for line in lines), ZERO)
        return ValuationReport(
            method=chosen, currency=self.currency, total_value=total, lines=tuple(lines)
        )

    def stocktake(
        self,
        counts: Iterable[Mapping[str, Any]] | Mapping[tuple[str, str], Any],
        *,
        apply: bool = False,
    ) -> StocktakeReport:
        """Reconcile counted quantities against expected levels.

        ``counts`` is either a mapping ``{(product, warehouse): counted}``
        or rows ``{"product_id": ..., "warehouse_id": ..., "counted": ...}``
        (SKUs/warehouse codes accepted). With ``apply=True`` each variance
        is adjusted into stock; otherwise nothing changes.
        """
        rows: list[tuple[str, str, Any]] = []
        if isinstance(counts, Mapping):
            rows = [(p, w, c) for (p, w), c in counts.items()]
        else:
            for row in counts:
                try:
                    rows.append((str(row["product_id"]), str(row["warehouse_id"]), row["counted"]))
                except KeyError as exc:
                    raise ValidationError(f"stocktake row is missing {exc}") from exc
        lines: list[StocktakeLine] = []
        for product_ref, warehouse_ref, counted_raw in rows:
            key = self._key(product_ref, warehouse_ref)
            counted = self._quantity(counted_raw, positive=False)
            expected = self._levels.get(key, ZERO)
            variance = counted - expected
            unit_cost = self._avg_cost.get(key, ZERO)
            if variance < 0 and expected > 0:
                fifo = self._fifo_value(key)
                unit_cost = fifo / expected if expected else unit_cost
            lines.append(
                StocktakeLine(
                    product_id=key[0],
                    sku=self._products[key[0]].sku,
                    warehouse_id=key[1],
                    expected=expected,
                    counted=counted,
                    variance=variance,
                    variance_value=self._money(variance * unit_cost),
                )
            )
            if apply and variance != 0:
                self.adjust(key[0], key[1], counted, reason="stocktake")
        total = sum((line.variance_value for line in lines), ZERO)
        return StocktakeReport(
            currency=self.currency,
            applied=apply,
            total_variance_value=total,
            lines=tuple(lines),
        )


# Re-exported for type checkers / hosts building count rows.
__all__ = [
    "Batch",
    "InventoryService",
    "IssueResult",
    "LowStockAlert",
    "Movement",
    "MovementKind",
    "PickPlan",
    "PickSuggestion",
    "Product",
    "StockLevel",
    "StocktakeLine",
    "StocktakeReport",
    "TransferResult",
    "ValuationLine",
    "ValuationMethod",
    "ValuationReport",
    "Warehouse",
]
