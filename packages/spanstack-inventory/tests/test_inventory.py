"""Tests for spanstack-inventory."""

from datetime import UTC, date, datetime, timedelta
from decimal import Decimal

import pytest

from spanstack_inventory import (
    DuplicateError,
    InsufficientStockError,
    InventoryService,
    MovementKind,
    NotFoundError,
    ValidationError,
    ValuationMethod,
)

NOW = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
TODAY = date(2026, 1, 1)


@pytest.fixture
def svc():
    return InventoryService("usd", clock=lambda: NOW)


@pytest.fixture
def stocked(svc):
    warehouse = svc.add_warehouse("main", "Main warehouse")
    other = svc.add_warehouse("east", "East warehouse")
    product = svc.add_product("widget-1", "Widget", reorder_point="5")
    return warehouse, other, product


def test_currency_required_and_validated():
    with pytest.raises(ValidationError):
        InventoryService("US")
    assert InventoryService("eur").currency == "EUR"


def test_warehouse_and_product_duplicates(svc, stocked):
    warehouse, _, product = stocked
    assert warehouse.code == "MAIN"
    assert product.sku == "WIDGET-1"
    with pytest.raises(DuplicateError):
        svc.add_warehouse("MAIN", "Again")
    with pytest.raises(DuplicateError):
        svc.add_product("widget-1", "Again")
    with pytest.raises(ValidationError):
        svc.add_product("", "No sku")
    # Lookup by code/SKU works too.
    assert svc.get_warehouse("main") is warehouse
    assert svc.get_product("WIDGET-1") is product
    with pytest.raises(NotFoundError):
        svc.get_product("nope")


def test_receive_and_stock_level(svc, stocked):
    warehouse, other, product = stocked
    movement = svc.receive(product.id, warehouse.id, "10", "2.50", reference="PO-1")
    assert movement.kind is MovementKind.RECEIVE
    assert movement.quantity_delta == Decimal(10)
    svc.receive("WIDGET-1", "EAST", 3, "2.50")
    assert svc.stock_level(product.id, warehouse.id) == Decimal(10)
    assert svc.stock_level(product.id) == Decimal(13)
    levels = svc.stock_levels(warehouse_id=other.id)
    assert len(levels) == 1 and levels[0].quantity == Decimal(3)


def test_float_and_bad_quantity_rejected(svc, stocked):
    warehouse, _, product = stocked
    with pytest.raises(ValidationError):
        svc.receive(product.id, warehouse.id, 1.5, "1")  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        svc.receive(product.id, warehouse.id, "0", "1")
    with pytest.raises(ValidationError):
        svc.receive(product.id, warehouse.id, "1", "-1")
    with pytest.raises(ValidationError):
        svc.issue(product.id, warehouse.id, "-2")


def test_issue_fifo_cost_of_goods(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00")
    svc.receive(product.id, warehouse.id, 10, "3.00")
    result = svc.issue(product.id, warehouse.id, 15)
    # 10 @ 2.00 + 5 @ 3.00
    assert result.cost_of_goods == Decimal("35.00")
    assert svc.stock_level(product.id, warehouse.id) == Decimal(5)
    assert len(result.movements) == 2
    assert all(m.kind is MovementKind.ISSUE for m in result.movements)


def test_no_negative_stock_by_default(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 4, "1")
    with pytest.raises(InsufficientStockError):
        svc.issue(product.id, warehouse.id, 5)
    assert svc.stock_level(product.id, warehouse.id) == Decimal(4)
    assert len(svc.list_movements(kind="issue")) == 0


def test_allow_negative_stock():
    svc = InventoryService("USD", clock=lambda: NOW, allow_negative=True)
    warehouse = svc.add_warehouse("A", "A")
    product = svc.add_product("P1", "P")
    svc.receive(product.id, warehouse.id, 2, "4.00")
    result = svc.issue(product.id, warehouse.id, 5)
    assert svc.stock_level(product.id, warehouse.id) == Decimal(-3)
    # 2 @ 4.00 + 3 shortfall at last average cost 4.00
    assert result.cost_of_goods == Decimal("20.00")
    assert svc.valuation().total_value == Decimal("0.00")


def test_transfer_between_warehouses(svc, stocked):
    warehouse, other, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00", lot_code="L1", expiry_date=date(2026, 6, 1))
    result = svc.transfer(product.id, warehouse.id, other.id, 4)
    assert svc.stock_level(product.id, warehouse.id) == Decimal(6)
    assert svc.stock_level(product.id, other.id) == Decimal(4)
    kinds = [m.kind for m in result.movements]
    assert kinds == [MovementKind.TRANSFER_OUT, MovementKind.TRANSFER_IN]
    assert all(m.transfer_id == result.transfer_id for m in result.movements)
    # Batch identity/expiry travelled with the stock.
    batches = svc.list_batches(product.id, other.id)
    assert len(batches) == 1
    assert batches[0].lot_code == "L1"
    assert batches[0].expiry_date == date(2026, 6, 1)
    assert batches[0].quantity == Decimal(4)


def test_transfer_validation(svc, stocked):
    warehouse, other, product = stocked
    svc.receive(product.id, warehouse.id, 2, "1")
    with pytest.raises(ValidationError):
        svc.transfer(product.id, warehouse.id, warehouse.id, 1)
    with pytest.raises(InsufficientStockError):
        svc.transfer(product.id, warehouse.id, other.id, 3)
    assert svc.stock_level(product.id, other.id) == Decimal(0)


def test_adjust_to_counted(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00")
    down = svc.adjust(product.id, warehouse.id, 7, reason="damage")
    assert down.quantity_delta == Decimal(-3)
    assert svc.stock_level(product.id, warehouse.id) == Decimal(7)
    up = svc.adjust(product.id, warehouse.id, 9, unit_cost="5.00")
    assert up.quantity_delta == Decimal(2)
    assert svc.valuation().total_value == Decimal(7) * 2 + Decimal(10)
    same = svc.adjust(product.id, warehouse.id, 9)
    assert same.quantity_delta == Decimal(0)
    with pytest.raises(ValidationError):
        svc.adjust(product.id, warehouse.id, -1)


def test_batches_and_fefo_pick(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 5, "1", lot_code="LATE", expiry_date=date(2026, 12, 1))
    svc.receive(product.id, warehouse.id, 5, "1", lot_code="EARLY", expiry_date=date(2026, 3, 1))
    svc.receive(product.id, warehouse.id, 5, "1", lot_code="NOEXP")
    batches = svc.list_batches(product.id, warehouse.id)
    assert [b.lot_code for b in batches] == ["EARLY", "LATE", "NOEXP"]
    plan = svc.fefo_pick(product.id, warehouse.id, 8)
    assert [(s.lot_code, s.quantity) for s in plan.suggestions] == [
        ("EARLY", Decimal(5)),
        ("LATE", Decimal(3)),
    ]
    assert plan.allocated == Decimal(8)
    assert plan.shortfall == Decimal(0)


def test_fefo_skips_expired_and_reports_shortfall(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 5, "1", lot_code="OLD", expiry_date=date(2025, 12, 31))
    svc.receive(product.id, warehouse.id, 2, "1", lot_code="NEW", expiry_date=date(2026, 6, 1))
    plan = svc.fefo_pick(product.id, warehouse.id, 4)
    assert [s.lot_code for s in plan.suggestions] == ["NEW"]
    assert plan.shortfall == Decimal(2)
    plan = svc.fefo_pick(product.id, warehouse.id, 4, include_expired=True)
    assert plan.allocated == Decimal(4)


def test_expired_and_expiring_batches(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 1, "1", lot_code="OLD", expiry_date=date(2025, 12, 1))
    svc.receive(
        product.id, warehouse.id, 1, "1", lot_code="SOON", expiry_date=TODAY + timedelta(days=10)
    )
    svc.receive(
        product.id, warehouse.id, 1, "1", lot_code="FAR", expiry_date=TODAY + timedelta(days=90)
    )
    assert [b.lot_code for b in svc.expired_batches()] == ["OLD"]
    assert [b.lot_code for b in svc.expiring_batches(30)] == ["SOON"]


def test_issue_specific_batch(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 5, "1.00", lot_code="A", expiry_date=date(2026, 3, 1))
    svc.receive(product.id, warehouse.id, 5, "9.00", lot_code="B", expiry_date=date(2026, 9, 1))
    batch_b = next(b for b in svc.list_batches(product.id, warehouse.id) if b.lot_code == "B")
    result = svc.issue(product.id, warehouse.id, 2, batch_id=batch_b.id)
    assert result.cost_of_goods == Decimal("18.00")
    assert batch_b.quantity == Decimal(3)
    with pytest.raises(InsufficientStockError):
        svc.issue(product.id, warehouse.id, 4, batch_id=batch_b.id)


def test_low_stock_alerts(svc, stocked):
    warehouse, other, product = stocked
    svc.receive(product.id, warehouse.id, 6, "1")
    assert svc.low_stock_alerts() == []
    svc.issue(product.id, warehouse.id, 2)  # 4 <= reorder point 5
    alerts = svc.low_stock_alerts()
    assert len(alerts) == 1
    assert alerts[0].sku == "WIDGET-1"
    assert alerts[0].quantity == Decimal(4)
    assert alerts[0].shortfall == Decimal(1)
    assert alerts[0].warehouse_id is None
    per_warehouse = svc.low_stock_alerts(warehouse_id=other.id)
    assert per_warehouse[0].quantity == Decimal(0)
    svc.set_reorder_point(product.id, 0)
    assert svc.low_stock_alerts() == []


def test_valuation_fifo_vs_weighted_average(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00")
    svc.receive(product.id, warehouse.id, 10, "4.00")
    svc.issue(product.id, warehouse.id, 10)
    fifo = svc.valuation(ValuationMethod.FIFO)
    average = svc.valuation("weighted_average")
    assert fifo.total_value == Decimal("40.00")  # 10 left @ 4.00
    assert average.total_value == Decimal("30.00")  # 10 left @ avg 3.00
    assert fifo.currency == "USD"
    assert fifo.lines[0].quantity == Decimal(10)


def test_valuation_filters(svc, stocked):
    warehouse, other, product = stocked
    svc.receive(product.id, warehouse.id, 2, "3.00")
    svc.receive(product.id, other.id, 1, "3.00")
    assert svc.valuation().total_value == Decimal("9.00")
    assert svc.valuation(warehouse_id=other.id).total_value == Decimal("3.00")
    assert svc.valuation(product_id="WIDGET-1").total_value == Decimal("9.00")


def test_stocktake_report_without_apply(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00")
    report = svc.stocktake({(product.id, warehouse.id): 8})
    line = report.lines[0]
    assert (line.expected, line.counted, line.variance) == (
        Decimal(10),
        Decimal(8),
        Decimal(-2),
    )
    assert line.variance_value == Decimal("-4.00")
    assert report.total_variance_value == Decimal("-4.00")
    assert report.applied is False
    assert svc.stock_level(product.id, warehouse.id) == Decimal(10)


def test_stocktake_apply_rows_form(svc, stocked):
    warehouse, other, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00")
    report = svc.stocktake(
        [
            {"product_id": "WIDGET-1", "warehouse_id": "MAIN", "counted": 12},
            {"product_id": "WIDGET-1", "warehouse_id": "EAST", "counted": 0},
        ],
        apply=True,
    )
    assert report.lines[0].variance == Decimal(2)
    assert report.lines[0].variance_value == Decimal("4.00")
    assert svc.stock_level(product.id, warehouse.id) == Decimal(12)
    assert svc.stock_level(product.id, other.id) == Decimal(0)
    assert len(svc.list_movements(kind="adjust")) == 1


def test_stocktake_bad_row(svc, stocked):
    with pytest.raises(ValidationError):
        svc.stocktake([{"product_id": "WIDGET-1"}])
    with pytest.raises(NotFoundError):
        svc.stocktake({("nope", "MAIN"): 1})


def test_movement_history_filters(svc, stocked):
    warehouse, other, product = stocked
    svc.receive(product.id, warehouse.id, 10, "1")
    svc.issue(product.id, warehouse.id, 3)
    svc.transfer(product.id, warehouse.id, other.id, 2)
    assert len(svc.list_movements()) == 4
    assert len(svc.list_movements(warehouse_id=other.id)) == 1
    assert len(svc.list_movements(product_id="WIDGET-1", kind="receive")) == 1
    assert all(m.at == NOW for m in svc.list_movements())


def test_fractional_quantities(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, "2.5", "4.00")
    result = svc.issue(product.id, warehouse.id, "1.25")
    assert result.cost_of_goods == Decimal("5.00")
    assert svc.stock_level(product.id, warehouse.id) == Decimal("1.25")


def test_average_cost_after_new_receipt(svc, stocked):
    warehouse, _, product = stocked
    svc.receive(product.id, warehouse.id, 10, "2.00")
    svc.issue(product.id, warehouse.id, 10)
    svc.receive(product.id, warehouse.id, 10, "6.00")
    assert svc.valuation("weighted_average").total_value == Decimal("60.00")
    assert svc.valuation("fifo").total_value == Decimal("60.00")


def test_naive_clock_rejected():
    svc = InventoryService("USD", clock=lambda: datetime(2026, 1, 1))
    warehouse = svc.add_warehouse("A", "A")
    product = svc.add_product("P1", "P")
    with pytest.raises(ValidationError):
        svc.receive(product.id, warehouse.id, 1, "1")
