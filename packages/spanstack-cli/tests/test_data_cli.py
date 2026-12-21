# `spanstack data ...` CLI (Milestone 9) against tmp CSV fixtures.
import json

import pytest
from spanstack_cli import __version__
from spanstack_cli.main import main

pytest.importorskip("spanstack_data")

CSV = "region,product,revenue\nNorth,Keyboard,100\nSouth,Mouse,200\nNorth,Mouse,300\n"


@pytest.fixture()
def sales(tmp_path):
    path = tmp_path / "sales.csv"
    path.write_text(CSV, encoding="utf-8")
    return path


def test_data_help(capsys):
    assert main(["data"]) == 0
    out = capsys.readouterr().out
    for command in ("import", "export", "describe", "query", "pivot", "chart", "report", "sheet"):
        assert command in out


def test_import_and_sheet(sales, tmp_path, capsys):
    out = tmp_path / "workbook.json"
    assert main(["data", "import", str(sales), "--out", str(out)]) == 0
    assert "Imported" in capsys.readouterr().out
    payload = json.loads(out.read_text(encoding="utf-8"))
    assert "sheets" in payload
    assert main(["data", "sheet", str(sales)]) == 0
    grid = capsys.readouterr().out
    assert "region" in grid and "North" in grid and "300" in grid
    # The saved workbook JSON is itself a valid input.
    assert main(["data", "sheet", str(out)]) == 0


def test_describe_query_pivot(sales, capsys):
    assert main(["data", "describe", str(sales)]) == 0
    assert capsys.readouterr().out.strip()
    assert main(["data", "query", str(sales), "revenue > 150"]) == 0
    out = capsys.readouterr().out
    assert "South" in out and "Keyboard" not in out
    assert (
        main(
            [
                "data",
                "pivot",
                str(sales),
                "--index",
                "region",
                "--columns",
                "product",
                "--values",
                "revenue",
                "--agg",
                "sum",
            ]
        )
        == 0
    )
    assert "North" in capsys.readouterr().out


def test_export_formats(sales, tmp_path, capsys):
    for fmt in ("xlsx", "csv", "json", "ods", "html", "md"):
        out = tmp_path / f"out.{fmt}"
        assert main(["data", "export", str(sales), "--format", fmt, "--out", str(out)]) == 0, fmt
        assert out.is_file() and out.stat().st_size > 0, fmt
    assert "North" in (tmp_path / "out.csv").read_text(encoding="utf-8")
    assert "| region |" in (tmp_path / "out.md").read_text(encoding="utf-8")
    assert "<" in (tmp_path / "out.html").read_text(encoding="utf-8")
    capsys.readouterr()


def test_chart_and_report(sales, tmp_path, capsys):
    svg = tmp_path / "chart.svg"
    assert (
        main(
            [
                "data",
                "chart",
                str(sales),
                "--type",
                "bar",
                "--x",
                "region",
                "--y",
                "revenue",
                "--title",
                "Revenue",
                "--out",
                str(svg),
            ]
        )
        == 0
    )
    assert "<svg" in svg.read_text(encoding="utf-8")
    for fmt, magic in (("html", b"<"), ("pdf", b"%PDF"), ("xlsx", b"PK")):
        out = tmp_path / f"report.{fmt}"
        assert (
            main(
                [
                    "data",
                    "report",
                    str(sales),
                    "--title",
                    "Sales",
                    "--format",
                    fmt,
                    "--out",
                    str(out),
                ]
            )
            == 0
        ), fmt
        assert out.read_bytes().startswith(magic), fmt
    capsys.readouterr()


def test_data_errors(tmp_path, capsys):
    assert main(["data", "describe", str(tmp_path / "missing.csv")]) == 1
    assert "error:" in capsys.readouterr().err
    bad = tmp_path / "data.exe"
    bad.write_bytes(b"MZ")
    assert main(["data", "import", str(bad)]) == 1
    assert "unsupported" in capsys.readouterr().err


def test_doctor_lists_82_packages(capsys):
    assert main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "spanstack_data" in out
    assert "packages      82" in out
    assert __version__ in out
