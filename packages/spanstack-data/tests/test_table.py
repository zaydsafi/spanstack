"""Analytics Table tests with hand-computed expectations."""

import math
import sqlite3
from pathlib import Path

import pytest
from spanstack_data import Table

SALES = [
    {"region": "North", "product": "a", "amount": 100, "qty": 2},
    {"region": "North", "product": "b", "amount": 50, "qty": 1},
    {"region": "South", "product": "a", "amount": 200, "qty": 4},
    {"region": "South", "product": "b", "amount": 25, "qty": 1},
    {"region": "South", "product": "a", "amount": 75, "qty": 3},
]


def sales() -> Table:
    return Table.from_records(SALES)


def test_construction_and_basics() -> None:
    table = Table(["a", "b"], [[1, 2], [3, 4]])
    assert table.shape == (2, 2)
    assert table.rows == [{"a": 1, "b": 2}, {"a": 3, "b": 4}]
    assert table["a"] == [1, 3]
    assert len(table) == 2
    assert table.to_records()[0] == {"a": 1, "b": 2}
    assert table.select("b").columns == ["b"]
    assert table.rename({"a": "x"}).columns == ["x", "b"]
    assert table.limit(1).shape == (1, 2)
    assert table.offset(1).rows[0]["a"] == 3
    assert table.head(1).shape == (1, 2)


def test_filter_and_sort() -> None:
    table = sales()
    assert table.filter(lambda row: row["amount"] > 60).shape[0] == 3
    assert table.filter("amount > 60 and region == 'South'").shape[0] == 2
    assert table.filter("region in ('North') or qty >= 4").shape[0] == 3
    assert table.filter("product contains 'a'").shape[0] == 3
    ordered = table.sort("amount", reverse=True)
    assert [row["amount"] for row in ordered.rows] == [200, 100, 75, 50, 25]


def test_group_by_hand_computed() -> None:
    grouped = sales().group_by("region", {"amount": ["sum", "mean", "count"], "qty": "max"})
    by_region = {row["region"]: row for row in grouped.rows}
    assert by_region["North"]["amount_sum"] == 150
    assert by_region["North"]["amount_mean"] == 75
    assert by_region["North"]["amount_count"] == 2
    assert by_region["North"]["qty_max"] == 2
    assert by_region["South"]["amount_sum"] == 300
    assert by_region["South"]["amount_mean"] == 100
    aliased = sales().group_by("region", {"total": ("amount", "sum"), "*": "count"})
    assert aliased.columns == ["region", "total", "count"]


def test_group_by_statistics() -> None:
    table = Table.from_records([{"g": "x", "v": v} for v in (1, 2, 3, 4)])
    row = table.group_by("g", {"v": ["median", "min", "max", "std", "q25"]}).rows[0]
    assert row["v_median"] == 2.5
    assert row["v_min"] == 1
    assert row["v_max"] == 4
    assert row["v_std"] == pytest.approx(math.sqrt(5 / 3))
    assert row["v_q25"] == 1.75


def test_join_variants() -> None:
    left = Table.from_records(
        [{"id": 1, "name": "ada"}, {"id": 2, "name": "bob"}, {"id": 3, "name": "cy"}]
    )
    right = Table.from_records(
        [{"id": 2, "score": 9}, {"id": 3, "score": 7}, {"id": 4, "score": 5}]
    )
    inner = left.join(right, on="id")
    assert [(r["id"], r["score"]) for r in inner.rows] == [(2, 9), (3, 7)]
    left_join = left.join(right, on="id", how="left")
    assert len(left_join.rows) == 3
    assert left_join.rows[0]["score"] is None
    right_join = left.join(right, on="id", how="right")
    assert len(right_join.rows) == 3
    assert right_join.rows[-1] == {"id": 4, "name": None, "score": 5}
    full = left.join(right, on="id", how="full")
    assert len(full.rows) == 4
    overlap = left.join(Table.from_records([{"id": 1, "name": "other"}]), on="id")
    assert overlap.columns == ["id", "name_x", "name_y"]


def test_pivot_and_melt() -> None:
    pivoted = sales().pivot("region", "product", "amount", aggfunc="sum", margins=True)
    by_region = {row["region"]: row for row in pivoted.rows}
    assert by_region["North"] == {"region": "North", "a": 100, "b": 50, "All": 150}
    assert by_region["South"]["a"] == 275
    assert by_region["All"]["All"] == 450
    melted = Table.from_records([{"id": 1, "x": 10, "y": 20}]).melt("id")
    assert melted.rows == [
        {"id": 1, "variable": "x", "value": 10},
        {"id": 1, "variable": "y", "value": 20},
    ]


def test_rolling_describe_correlation_histogram() -> None:
    table = Table.from_records([{"v": v, "w": v * 2} for v in (1, 2, 3, 4)])
    rolled = table.rolling("v", 2, "mean")
    assert [row["v_rolling_mean"] for row in rolled.rows] == [1, 1.5, 2.5, 3.5]
    described = table.describe()
    stats = {row["statistic"]: row for row in described.rows}
    assert stats["count"]["v"] == 4
    assert stats["mean"]["v"] == 2.5
    assert stats["min"]["v"] == 1
    assert stats["50%"]["v"] == 2.5
    assert stats["max"]["w"] == 8
    correlation = table.correlation()
    assert correlation.rows[0]["v"] == pytest.approx(1.0)
    assert correlation.rows[0]["w"] == pytest.approx(1.0)
    histogram = Table.from_records([{"v": v} for v in range(10)]).histogram("v", bins=5)
    assert [row["count"] for row in histogram.rows] == [2, 2, 2, 2, 2]
    assert histogram.rows[0]["bin_start"] == 0


def test_cleaning() -> None:
    table = Table.from_records(
        [
            {"name": " ada ", "score": "42"},
            {"name": "ada", "score": 42},
            {"name": "bob", "score": None},
        ]
    )
    cleaned = table.clean()
    assert cleaned.rows == [
        {"name": "ada", "score": 42},
        {"name": "bob", "score": None},
    ]
    assert cleaned.fillna(0).rows[1]["score"] == 0
    assert cleaned.fillna({"score": -1}).rows[1]["score"] == -1
    assert cleaned.dropna().shape[0] == 1
    assert sales().distinct(subset=["region"]).shape[0] == 2


def test_outliers() -> None:
    table = Table.from_records([{"v": v} for v in [10, 11, 9, 10, 12, 11, 10, 500]])
    flagged = table.outliers("v", method="iqr")
    assert [row["is_outlier"] for row in flagged.rows][-1] is True
    assert sum(row["is_outlier"] for row in flagged.rows) == 1
    zflagged = Table.from_records([{"v": v} for v in [0] * 20 + [100]]).outliers(
        "v", method="zscore"
    )
    assert zflagged.rows[-1]["is_outlier"] is True


def test_query_dsl_full_pipeline() -> None:
    result = sales().query(
        "where amount > 40 and region == 'South' "
        "| group by product agg sum(amount) as total, count(*) as n "
        "| sort total desc | limit 10"
    )
    assert result.rows == [
        {"product": "a", "total": 275, "n": 2},
    ]
    selected = sales().query("where qty >= 2 | select region, amount | sort amount")
    assert selected.columns == ["region", "amount"]
    assert [row["amount"] for row in selected.rows] == [75, 100, 200]
    with pytest.raises((ValueError, KeyError)):
        sales().query("where nosuch > 1")
    with pytest.raises(ValueError):
        sales().query("where amount > ; DROP TABLE x")


def test_from_sqlite(tmp_path: Path) -> None:
    db_path = tmp_path / "data.db"
    connection = sqlite3.connect(db_path)
    connection.execute("CREATE TABLE t (id INTEGER, name TEXT)")
    connection.executemany("INSERT INTO t VALUES (?, ?)", [(1, "ada"), (2, "bob")])
    connection.commit()
    connection.close()
    table = Table.from_sqlite(db_path, "SELECT * FROM t WHERE id > ?", (1,))
    assert table.rows == [{"id": 2, "name": "bob"}]


def test_from_orm_duck_typed() -> None:
    class Item:
        def __init__(self, name: str, qty: int) -> None:
            self.name = name
            self.qty = qty

        def to_dict(self) -> dict:
            return {"name": self.name, "qty": self.qty}

    class Query:
        def get(self) -> list[Item]:
            return [Item("a", 1), Item("b", 2)]

    class Model:
        @staticmethod
        def query() -> Query:
            return Query()

    table = Table.from_orm(Model)
    assert table.rows == [{"name": "a", "qty": 1}, {"name": "b", "qty": 2}]

    class AllModel:
        @staticmethod
        def all() -> list[dict]:
            return [{"x": 1}]

    assert Table.from_orm(AllModel).rows == [{"x": 1}]


def test_table_exports() -> None:
    table = sales()
    assert "region,product,amount,qty" in table.to_csv()
    assert '"region": "North"' in table.to_json()
    workbook = table.to_workbook("Sales")
    assert workbook.sheet("Sales").value("A1") == "region"
    assert Table.from_csv("a,b\n1,2\n").rows == [{"a": 1, "b": 2}]
    assert Table.from_json('[{"a": 1}]').rows == [{"a": 1}]
