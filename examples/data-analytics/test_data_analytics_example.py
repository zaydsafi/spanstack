# Data-analytics example: deterministic dataset + generated outputs.
import subprocess
import sys
from pathlib import Path

import pytest

pytest.importorskip("spanstack_data")

HERE = Path(__file__).parent


def test_dataset_is_deterministic(tmp_path):
    out = tmp_path / "sales.csv"
    result = subprocess.run(
        [sys.executable, str(HERE / "generate_sales.py"), str(out)],
        capture_output=True,
        text=True,
        timeout=30,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert out.read_bytes() == (HERE / "sales.csv").read_bytes()


def test_analyze_generates_outputs(tmp_path):
    result = subprocess.run(
        [sys.executable, str(HERE / "analyze.py"), "--out", str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert "revenue by region" in result.stdout
    for name in ("report.html", "report.pdf", "workbook.xlsx"):
        assert (tmp_path / name).stat().st_size > 0
    assert (tmp_path / "report.pdf").read_bytes().startswith(b"%PDF")
    for name in ("revenue-by-region.svg", "revenue-by-month.svg", "units-by-product.svg"):
        assert "<svg" in (tmp_path / "charts" / name).read_text(encoding="utf-8")


def test_workbook_formulas(tmp_path):
    from spanstack_data import loads_xlsx

    committed = HERE / "workbook.xlsx"
    if committed.exists():
        source = committed
    else:
        # Binary outputs are not in the GitHub snapshot; regenerate.
        result = subprocess.run(
            [sys.executable, str(HERE / "build_workbook.py"), "--out", str(tmp_path)],
            capture_output=True,
            text=True,
            timeout=60,
            check=False,
        )
        assert result.returncode == 0, result.stderr
        source = tmp_path / "workbook.xlsx"
    workbook = loads_xlsx(source.read_bytes())
    workbook.recalculate()
    summary = workbook.sheet("Summary")
    assert summary.value("B2") > 0  # total revenue =SUM(...)
    assert summary.value("B13") == summary.value("B8")  # lookup == North SUMIF
