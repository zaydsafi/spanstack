# Studio /api/data/* contract (Milestone 9 backend).
import base64
import io
import zipfile

import pytest
from spanstack_http import TestClient
from spanstack_studio import create_studio_app
from spanstack_studio.data_service import DataService, sanitize_filename
from spanstack_studio.errors import StudioError

pytest.importorskip("spanstack_data")

TOKEN = "test-token"
HEADERS = {"x-studio-token": TOKEN}
CSV = b"region,product,revenue\nNorth,Keyboard,100\nSouth,Mouse,200\nNorth,Mouse,300\n"


@pytest.fixture()
def client(tmp_path):
    app = create_studio_app(
        tmp_path, token=TOKEN, config_dir=tmp_path / "config", watch_interval=None
    )
    yield TestClient(app), app, tmp_path
    app.state["studio"].close()


def import_csv(http, filename="sales.csv", content=CSV):
    response = http.post(
        "/api/data/import",
        json_data={
            "filename": filename,
            "content_base64": base64.b64encode(content).decode(),
        },
        headers=HEADERS,
    )
    assert response.status_code == 201, response.text
    return response.json()["workbook"]


def test_data_requires_token(client):
    http, _app, _tmp = client
    assert http.get("/api/data/workbooks").status_code == 401
    assert http.get("/api/data/info").status_code == 401
    info = http.get("/api/data/info", headers=HEADERS).json()
    assert info["available"] is True
    assert "xlsx" in info["imports"] and "ods" in info["exports"]


def test_import_list_get_and_cell_formula(client):
    http, _app, tmp_path = client
    workbook = import_csv(http)
    assert workbook["id"] == "sales"
    assert (tmp_path / ".spanstack" / "data" / "sales.json").is_file()
    listing = http.get("/api/data/workbooks", headers=HEADERS).json()["workbooks"]
    assert [entry["id"] for entry in listing] == ["sales"]

    sheet = workbook["sheets"][0]
    assert sheet["name"] == "sales"
    assert sheet["values"][0][:3] == ["region", "product", "revenue"]
    assert sheet["cells"]["C2"]["value"] == 100
    assert "validationErrors" in sheet and "conditionalFormats" in sheet

    edited = http.post(
        "/api/data/workbooks/sales/cell",
        json_data={"sheet": "sales", "ref": "C5", "value": "=SUM(C2:C4)"},
        headers=HEADERS,
    )
    assert edited.status_code == 200, edited.text
    cell = edited.json()["workbook"]["sheets"][0]["cells"]["C5"]
    assert cell["value"] == 600
    assert cell["formula"] == "=SUM(C2:C4)"

    # Recalculation follows edits to precedents.
    edited = http.post(
        "/api/data/workbooks/sales/cell",
        json_data={"sheet": "sales", "ref": "C2", "value": "150"},
        headers=HEADERS,
    ).json()["workbook"]
    assert edited["sheets"][0]["cells"]["C5"]["value"] == 650


def test_multipart_import_and_create(client):
    http, _app, _tmp = client
    response = http.post(
        "/api/data/import",
        files={"file": ("notes.csv", b"a,b\n1,2\n", "text/csv")},
        headers=HEADERS,
    )
    assert response.status_code == 201, response.text
    created = http.post("/api/data/workbooks", json_data={"name": "Budget"}, headers=HEADERS)
    assert created.status_code == 201
    assert created.json()["workbook"]["sheets"]
    assert http.delete("/api/data/workbooks/budget", headers=HEADERS).json()["ok"]
    assert http.get("/api/data/workbooks/budget", headers=HEADERS).status_code == 404


def test_sheets_structure_and_table_sort_filter(client):
    http, _app, _tmp = client
    import_csv(http)
    added = http.post(
        "/api/data/workbooks/sales/sheets",
        json_data={"name": "Summary"},
        headers=HEADERS,
    ).json()["workbook"]
    assert [s["name"] for s in added["sheets"]] == ["sales", "Summary"]
    http.post(
        "/api/data/workbooks/sales/cell",
        json_data={"sheet": "Summary", "ref": "A1", "value": "=SUM(sales!C2:C4)"},
        headers=HEADERS,
    )
    inserted = http.post(
        "/api/data/workbooks/sales/structure",
        json_data={"sheet": "sales", "kind": "row", "action": "insert", "index": 2},
        headers=HEADERS,
    )
    assert inserted.status_code == 200, inserted.text
    deleted = http.post(
        "/api/data/workbooks/sales/structure",
        json_data={"sheet": "sales", "kind": "row", "action": "delete", "index": 2},
        headers=HEADERS,
    )
    assert deleted.status_code == 200, deleted.text
    assert (
        http.delete("/api/data/workbooks/sales/sheets/Summary", headers=HEADERS).status_code == 200
    )

    table = http.post(
        "/api/data/workbooks/sales/table",
        json_data={
            "sheet": "sales",
            "sort": {"column": "revenue", "descending": True},
            "filter": {"column": "region", "op": "=", "value": "North"},
        },
        headers=HEADERS,
    ).json()["table"]
    assert table["columns"][:3] == ["region", "product", "revenue"]
    assert [row["revenue"] for row in table["rows"]] == [300, 100]


def test_analytics_chart_report_export(client):
    http, _app, _tmp = client
    import_csv(http)
    for operation, params in (
        ("describe", {}),
        ("groupby", {"keys": ["region"], "aggs": {"revenue": "sum"}}),
        (
            "pivot",
            {
                "index": "region",
                "columns": "product",
                "values": "revenue",
                "aggfunc": "sum",
            },
        ),
        ("query", {"dsl": "revenue > 150"}),
    ):
        response = http.post(
            "/api/data/workbooks/sales/analytics",
            json_data={"sheet": "sales", "operation": operation, "params": params},
            headers=HEADERS,
        )
        assert response.status_code == 200, (operation, response.text)
        table = response.json()["table"]
        assert table["columns"] and table["rows"], operation

    chart = http.post(
        "/api/data/workbooks/sales/chart",
        json_data={
            "sheet": "sales",
            "spec": {"type": "bar", "x": "region", "y": "revenue", "title": "Revenue"},
        },
        headers=HEADERS,
    )
    assert chart.status_code == 200, chart.text
    assert "<svg" in chart.json()["svg"]

    report = http.post(
        "/api/data/workbooks/sales/report",
        json_data={
            "sheet": "sales",
            "title": "Sales report",
            "includeTable": True,
            "includeKpis": True,
            "includeChart": True,
            "chart": {"type": "bar", "x": "region", "y": "revenue"},
        },
        headers=HEADERS,
    )
    assert report.status_code == 200, report.text
    assert "Sales report" in report.json()["html"]

    for fmt, magic in (("pdf", b"%PDF"), ("xlsx", b"PK"), ("csv", b"PK")):
        download = http.post(
            "/api/data/workbooks/sales/report/download",
            json_data={"sheet": "sales", "title": "Sales report", "format": fmt},
            headers=HEADERS,
        )
        assert download.status_code == 200, (fmt, download.text)
        assert download.content.startswith(magic), fmt
        assert "attachment" in download.headers.get("content-disposition", "")

    for fmt in ("xlsx", "csv", "json", "ods"):
        exported = http.get(
            f"/api/data/workbooks/sales/export?format={fmt}&sheet=sales",
            headers=HEADERS,
        )
        assert exported.status_code == 200, (fmt, exported.text)
        assert exported.content
    csv_export = http.get(
        "/api/data/workbooks/sales/export?format=csv&sheet=sales", headers=HEADERS
    )
    assert b"region" in csv_export.content and b"North" in csv_export.content
    xlsx_export = http.get("/api/data/workbooks/sales/export?format=xlsx", headers=HEADERS)
    with zipfile.ZipFile(io.BytesIO(xlsx_export.content)) as archive:
        assert archive.namelist()


def test_import_confinement_and_validation(client, tmp_path):
    http, _app, _tmp = client
    # Traversal in the filename is sanitized; storage stays in .spanstack/data.
    workbook = import_csv(http, filename="../../evil.csv")
    assert workbook["id"] == "evil"
    assert (tmp_path / ".spanstack" / "data" / "evil.json").is_file()
    assert not (tmp_path.parent / "evil.json").exists()
    assert sanitize_filename("..\\..\\evil.csv") == "evil.csv"

    service = DataService(tmp_path)
    with pytest.raises(StudioError):
        service._path_for("../secret")
    with pytest.raises(StudioError):
        service.get_workbook("..%2Fsecret")
    assert http.get("/api/data/workbooks/..%2Fsecret", headers=HEADERS).status_code in (400, 404)

    bad = http.post(
        "/api/data/import",
        json_data={
            "filename": "payload.exe",
            "contentBase64": base64.b64encode(b"MZ").decode(),
        },
        headers=HEADERS,
    )
    assert bad.status_code == 400 and "error" in bad.json()
    empty = http.post(
        "/api/data/import",
        json_data={"filename": "empty.csv", "contentBase64": ""},
        headers=HEADERS,
    )
    assert empty.status_code == 400
    missing = http.get("/api/data/workbooks/nope", headers=HEADERS)
    assert missing.status_code == 404
    bad_op = http.post(
        "/api/data/workbooks/evil/analytics",
        json_data={"operation": "explode", "params": {}},
        headers=HEADERS,
    )
    assert bad_op.status_code == 400


def test_missing_core_package_is_501_not_crash(client, monkeypatch):
    import sys

    http, _app, _tmp = client
    monkeypatch.setitem(sys.modules, "spanstack_data", None)
    info = http.get("/api/data/info", headers=HEADERS)
    assert info.status_code == 200 and info.json()["available"] is False
    listing = http.get("/api/data/workbooks", headers=HEADERS)
    assert listing.status_code == 501
    assert "spanstack-data" in listing.json()["error"]
    # The rest of Studio still works.
    assert http.get("/api/studio/info", headers=HEADERS).status_code == 200
