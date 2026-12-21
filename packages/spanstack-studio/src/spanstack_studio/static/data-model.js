// Spanstack Studio Data view — pure helpers (Milestone 9, node-tested).
// No DOM access here: cell references, the grid model, conditional
// formatting/validation lookups and API payload builders.

export function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

/** 1-based column index -> letters (1=A, 27=AA). */
export function columnName(index) {
  let letters = "";
  let value = index;
  while (value > 0) {
    const remainder = (value - 1) % 26;
    letters = String.fromCharCode(65 + remainder) + letters;
    value = Math.floor((value - 1) / 26);
  }
  return letters;
}

/** Letters -> 1-based column index (A=1, AA=27); 0 when invalid. */
export function columnIndex(letters) {
  if (!/^[A-Za-z]{1,3}$/.test(String(letters))) return 0;
  let value = 0;
  for (const char of String(letters).toUpperCase()) {
    value = value * 26 + (char.charCodeAt(0) - 64);
  }
  return value;
}

/** "B3" -> { ref: "B3", row: 3, column: 2 } or null. */
export function parseCellRef(ref) {
  const match = /^\$?([A-Za-z]{1,3})\$?(\d{1,7})$/.exec(String(ref ?? "").trim());
  if (!match) return null;
  const column = columnIndex(match[1]);
  const row = Number(match[2]);
  if (!column || row < 1) return null;
  return { ref: `${columnName(column)}${row}`, row, column };
}

export function cellRef(row, column) {
  return `${columnName(column)}${row}`;
}

export function displayValue(value) {
  if (value === null || value === undefined) return "";
  if (typeof value === "boolean") return value ? "TRUE" : "FALSE";
  if (typeof value === "number") {
    return Number.isInteger(value) ? String(value) : String(Math.round(value * 1e10) / 1e10);
  }
  return String(value);
}

const SAFE_COLOR = /^(#[0-9a-fA-F]{3,8}|[a-zA-Z]+|rgba?\([\d\s.,%]+\))$/;

/** Whitelist style keys/colors so sheet styles cannot inject CSS. */
export function safeCellStyle(style) {
  if (!style || typeof style !== "object") return {};
  const out = {};
  const background = style.background ?? style.backgroundColor ?? style.fill;
  if (typeof background === "string" && SAFE_COLOR.test(background)) {
    out.background = background;
  }
  if (typeof style.color === "string" && SAFE_COLOR.test(style.color)) {
    out.color = style.color;
  }
  if (style.bold || style.fontWeight === "bold" || style.fontWeight === 700) {
    out.fontWeight = "700";
  }
  if (style.italic || style.fontStyle === "italic") out.fontStyle = "italic";
  if (["left", "center", "right"].includes(style.align ?? style.textAlign)) {
    out.textAlign = style.align ?? style.textAlign;
  }
  return out;
}

export function styleToCss(style) {
  return Object.entries(safeCellStyle(style))
    .map(([key, value]) => `${key.replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`)}:${value}`)
    .join(";");
}

/** Merged conditional-format style for one cell ref. */
export function conditionalStyleFor(ref, conditionalFormats) {
  const merged = {};
  for (const rule of conditionalFormats ?? []) {
    const matches = rule?.matches ?? (rule?.ref ? [rule.ref] : []);
    if (matches.map((m) => String(m).toUpperCase()).includes(String(ref).toUpperCase())) {
      Object.assign(merged, safeCellStyle(rule.style ?? rule));
    }
  }
  return merged;
}

/** Validation errors grouped by cell ref: { A1: ["message", ...] }. */
export function validationByRef(validationErrors) {
  const grouped = {};
  for (const error of validationErrors ?? []) {
    const ref = error?.ref ? String(error.ref).toUpperCase() : "";
    if (!ref) continue;
    (grouped[ref] ??= []).push(String(error.message ?? error));
  }
  return grouped;
}

/**
 * Grid model for one sheet detail ({cells, values, maxRow, maxColumn,
 * conditionalFormats, validationErrors}). Extra blank rows/columns are
 * padded so the grid stays editable beyond the current data.
 */
export function gridModel(sheet, { padRows = 5, padColumns = 2, maxRows = 200, maxColumns = 40 } = {}) {
  const dataRows = Math.max(sheet?.maxRow ?? 0, sheet?.values?.length ?? 0);
  const dataColumns = Math.max(
    sheet?.maxColumn ?? 0,
    ...(sheet?.values ?? []).map((row) => row?.length ?? 0),
    0,
  );
  const rowCount = Math.min(Math.max(dataRows + padRows, 10), maxRows);
  const columnCount = Math.min(Math.max(dataColumns + padColumns, 6), maxColumns);
  const invalid = validationByRef(sheet?.validationErrors);
  const columns = Array.from({ length: columnCount }, (_, i) => columnName(i + 1));
  const rows = [];
  for (let row = 1; row <= rowCount; row++) {
    const cells = [];
    for (let column = 1; column <= columnCount; column++) {
      const ref = cellRef(row, column);
      const detail = sheet?.cells?.[ref] ?? {};
      const value = detail.value ?? sheet?.values?.[row - 1]?.[column - 1] ?? null;
      const style = {
        ...safeCellStyle(detail.style),
        ...conditionalStyleFor(ref, sheet?.conditionalFormats),
      };
      cells.push({
        ref,
        row,
        column,
        value,
        formula: detail.formula ?? null,
        display: displayValue(value),
        style,
        errors: invalid[ref] ?? [],
      });
    }
    rows.push({ index: row, cells });
  }
  return { columns, rows, dataRows, dataColumns, truncated: !!sheet?.truncated };
}

/** Header-row column names of a sheet (for sort/filter/chart pickers). */
export function headerColumns(sheet) {
  const firstRow = sheet?.values?.[0] ?? [];
  const names = firstRow.map((value) => displayValue(value).trim()).filter(Boolean);
  if (names.length) return names;
  return Array.from({ length: sheet?.maxColumn ?? 0 }, (_, i) => columnName(i + 1));
}

export function buildCellEditPayload(sheet, ref, rawValue) {
  const parsed = parseCellRef(ref);
  if (!parsed) throw new Error(`invalid cell reference: ${ref}`);
  return { sheet, ref: parsed.ref, value: rawValue };
}

/** "revenue:sum, qty:avg" -> { revenue: "sum", qty: "avg" }. */
export function parseAggsInput(text) {
  const aggs = {};
  for (const part of String(text ?? "").split(",")) {
    const [column, func] = part.split(":").map((piece) => piece?.trim());
    if (column) aggs[column] = func || "sum";
  }
  return aggs;
}

export function parseKeysInput(text) {
  return String(text ?? "")
    .split(",")
    .map((piece) => piece.trim())
    .filter(Boolean);
}

export function buildAnalyticsPayload(sheet, operation, inputs = {}) {
  const params = {};
  if (operation === "groupby") {
    params.keys = parseKeysInput(inputs.keys);
    params.aggs = parseAggsInput(inputs.aggs);
  } else if (operation === "pivot") {
    params.index = inputs.index || null;
    params.columns = inputs.columns || null;
    params.values = inputs.values || null;
    params.aggfunc = inputs.agg || "sum";
  } else if (operation === "query") {
    params.dsl = String(inputs.dsl ?? "").trim();
  }
  return { sheet, operation, params };
}

export function buildTablePayload(sheet, { sortColumn, descending, filterColumn, filterOp, filterValue } = {}) {
  const payload = { sheet };
  if (sortColumn) payload.sort = { column: sortColumn, descending: !!descending };
  if (filterColumn && filterValue !== "" && filterValue !== undefined) {
    payload.filter = { column: filterColumn, op: filterOp || "=", value: filterValue };
  }
  return payload;
}

export function buildChartPayload(sheet, { type, x, y, title, theme } = {}) {
  return {
    sheet,
    spec: {
      type: type || "bar",
      x: x || null,
      y: y || null,
      title: title || "",
      theme: theme || null,
      format: "svg",
    },
  };
}

export function buildReportPayload(sheet, { title, includeTable, includeChart, includeKpis, chart } = {}) {
  const payload = {
    sheet,
    title: title || "Report",
    includeTable: includeTable !== false,
    includeChart: !!includeChart,
    includeKpis: !!includeKpis,
  };
  if (includeChart && chart) payload.chart = chart;
  return payload;
}

/** Render an analytics/table result ({columns, rows}) as an HTML table. */
export function resultTableHtml(table, limit = 100) {
  const columns = table?.columns ?? [];
  const rows = table?.rows ?? [];
  if (!columns.length) return '<p class="muted">No columns.</p>';
  const head = columns.map((column) => `<th>${escapeHtml(column)}</th>`).join("");
  const body = rows
    .slice(0, limit)
    .map(
      (row) =>
        `<tr>${columns
          .map((column) => `<td>${escapeHtml(displayValue(row?.[column]))}</td>`)
          .join("")}</tr>`,
    )
    .join("");
  const more =
    rows.length > limit ? `<p class="muted">${rows.length - limit} more rows…</p>` : "";
  return `<table class="data-result"><thead><tr>${head}</tr></thead><tbody>${body}</tbody></table>${more}`;
}
