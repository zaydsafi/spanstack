// Spanstack Studio Data view pure model (static/data-model.js).
// Run: node --test packages/spanstack-frontend/js/tests/*.test.js
import assert from "node:assert/strict";
import test from "node:test";

import {
  buildAnalyticsPayload, buildCellEditPayload, buildChartPayload,
  buildReportPayload, buildTablePayload, cellRef, columnIndex,
  columnName, conditionalStyleFor, displayValue, gridModel,
  headerColumns, parseAggsInput, parseCellRef, resultTableHtml,
  safeCellStyle, styleToCss, validationByRef,
} from "../../../spanstack-studio/src/spanstack_studio/static/data-model.js";

test("cell refs round-trip", () => {
  assert.equal(columnName(1), "A");
  assert.equal(columnName(27), "AA");
  assert.equal(columnIndex("AA"), 27);
  assert.equal(columnIndex("bad!"), 0);
  assert.deepEqual(parseCellRef("$b$3"), { ref: "B3", row: 3, column: 2 });
  assert.equal(parseCellRef("nope"), null);
  assert.equal(cellRef(3, 2), "B3");
});

test("grid model pads, formats and marks formulas/errors", () => {
  const sheet = {
    name: "sales",
    maxRow: 2,
    maxColumn: 2,
    values: [["region", "revenue"], ["North", 100]],
    cells: {
      B2: { value: 100, formula: null, style: { bold: true } },
      B3: { value: 100, formula: "=SUM(B2:B2)", style: null },
    },
    validationErrors: [{ ref: "A2", message: "required" }],
    conditionalFormats: [
      { range: "B2:B3", operator: ">", value: 50, style: { background: "#123456" }, matches: ["B2"] },
    ],
  };
  const model = gridModel(sheet);
  assert.ok(model.rows.length >= 10);
  assert.equal(model.columns[0], "A");
  const b2 = model.rows[1].cells[1];
  assert.equal(b2.display, "100");
  assert.equal(b2.style.background, "#123456");
  assert.equal(b2.style.fontWeight, "700");
  assert.equal(model.rows[2].cells[1].formula, "=SUM(B2:B2)");
  assert.deepEqual(model.rows[1].cells[0].errors, ["required"]);
  assert.deepEqual(headerColumns(sheet), ["region", "revenue"]);
  assert.equal(displayValue(true), "TRUE");
  assert.equal(displayValue(null), "");
});

test("style sanitization drops unsafe CSS", () => {
  assert.deepEqual(safeCellStyle({ background: "red; } body { display:none" }), {});
  assert.deepEqual(safeCellStyle({ color: "#06b6d4", bold: true }), {
    color: "#06b6d4",
    fontWeight: "700",
  });
  assert.match(styleToCss({ backgroundColor: "#101426" }), /background:#101426/);
  assert.deepEqual(
    conditionalStyleFor("B2", [{ matches: ["b2"], style: { background: "gold" } }]),
    { background: "gold" },
  );
  assert.deepEqual(validationByRef([{ ref: "a1", message: "x" }]), { A1: ["x"] });
});

test("payload builders", () => {
  assert.deepEqual(buildCellEditPayload("sales", "c5", "=SUM(C2:C4)"), {
    sheet: "sales",
    ref: "C5",
    value: "=SUM(C2:C4)",
  });
  assert.throws(() => buildCellEditPayload("sales", "??", 1));
  assert.deepEqual(parseAggsInput("revenue:sum, qty:avg, bad"), {
    revenue: "sum",
    qty: "avg",
    bad: "sum",
  });
  assert.deepEqual(
    buildAnalyticsPayload("sales", "groupby", { keys: "region, product", aggs: "revenue:sum" }),
    {
      sheet: "sales",
      operation: "groupby",
      params: { keys: ["region", "product"], aggs: { revenue: "sum" } },
    },
  );
  assert.deepEqual(buildAnalyticsPayload("sales", "query", { dsl: " revenue > 1 " }).params, {
    dsl: "revenue > 1",
  });
  assert.deepEqual(
    buildTablePayload("sales", {
      sortColumn: "revenue",
      descending: true,
      filterColumn: "region",
      filterOp: "=",
      filterValue: "North",
    }),
    {
      sheet: "sales",
      sort: { column: "revenue", descending: true },
      filter: { column: "region", op: "=", value: "North" },
    },
  );
  assert.equal(buildChartPayload("sales", { type: "line", x: "month", y: "revenue" }).spec.type, "line");
  const report = buildReportPayload("sales", { title: "Sales", includeChart: true, chart: { type: "bar" } });
  assert.equal(report.includeTable, true);
  assert.equal(report.chart.type, "bar");
});

test("result table html escapes values", () => {
  const html = resultTableHtml({
    columns: ["region", "revenue"],
    rows: [{ region: "<script>", revenue: 100 }],
  });
  assert.match(html, /&lt;script&gt;/);
  assert.doesNotMatch(html, /<script>/);
  assert.match(resultTableHtml({ columns: [], rows: [] }), /No columns/);
});
