// Spanstack Studio — Data view (Milestone 9).
// Lazy-loaded by app.js the first time the Data view is opened, so a
// missing /api/data backend never breaks Studio startup. Vanilla ESM.
// Talks to /api/data/* (see data-model.js for the pure helpers).
import {
  buildAnalyticsPayload, buildCellEditPayload, buildChartPayload,
  buildReportPayload, buildTablePayload, displayValue, escapeHtml,
  gridModel, headerColumns, parseCellRef, resultTableHtml, styleToCss,
} from "./data-model.js";

const $ = (id) => document.getElementById(id);

let api = null; // (path, options) => Promise<json>, throws on HTTP error
let note = () => {};
let token = "";
let started = false;

const S = {
  workbooks: [],
  workbook: null, // detail {id, name, sheets:[...]}
  sheetName: null,
  selectedRef: "A1",
};

const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
const sheet = () =>
  S.workbook?.sheets.find((entry) => entry.name === S.sheetName) || S.workbook?.sheets[0] || null;
const workbookPath = (suffix = "") =>
  `/api/data/workbooks/${encodeURIComponent(S.workbook.id)}${suffix}`;

function banner(message) {
  const el = $("data-banner");
  el.hidden = !message;
  el.textContent = message || "";
}

async function guard(action) {
  try {
    banner("");
    await action();
  } catch (err) {
    banner(err.message);
    note(`data: ${err.message}`);
  }
}

function requireWorkbook() {
  if (!S.workbook) throw new Error("open or import a workbook first");
}

/* ---------------- workbook list / import ---------------- */

async function loadWorkbooks(selectId = null) {
  const data = await api("/api/data/workbooks");
  S.workbooks = data.workbooks || [];
  const picker = $("data-workbook-picker");
  picker.innerHTML = S.workbooks.length
    ? S.workbooks
        .map(
          (wb) =>
            `<option value="${escapeHtml(wb.id)}">${escapeHtml(wb.name)} (${escapeHtml(wb.id)})</option>`,
        )
        .join("")
    : '<option value="">No workbooks yet</option>';
  const wanted = selectId || S.workbook?.id || S.workbooks[0]?.id;
  if (wanted && S.workbooks.some((wb) => wb.id === wanted)) {
    picker.value = wanted;
    await openWorkbook(wanted);
  } else {
    S.workbook = null;
    renderAll();
  }
}

async function openWorkbook(id) {
  const data = await api(`/api/data/workbooks/${encodeURIComponent(id)}`);
  setWorkbook(data.workbook);
}

function setWorkbook(workbook) {
  S.workbook = workbook;
  if (!workbook?.sheets.some((entry) => entry.name === S.sheetName)) {
    S.sheetName = workbook?.sheets[0]?.name || null;
  }
  if (workbook) $("data-workbook-picker").value = workbook.id;
  renderAll();
}

async function importFile(file) {
  const buffer = await file.arrayBuffer();
  let binary = "";
  const bytes = new Uint8Array(buffer);
  for (let i = 0; i < bytes.length; i += 0x8000) {
    binary += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  }
  const data = await post("/api/data/import", {
    filename: file.name,
    contentBase64: btoa(binary),
  });
  note(`imported ${file.name}`);
  await loadWorkbooks(data.workbook.id);
}

/* ---------------- rendering ---------------- */

function renderAll() {
  renderGrid();
  renderSheetTabs();
  renderColumnPickers();
  renderValidation();
}

function renderGrid() {
  const current = sheet();
  const grid = $("data-grid");
  $("data-empty").hidden = !!current;
  grid.hidden = !current;
  if (!current) {
    grid.innerHTML = "";
    $("data-selected-ref").textContent = "—";
    return;
  }
  const model = gridModel(current);
  const head = `<thead><tr><th class="data-corner"></th>${model.columns
    .map((column) => `<th>${column}</th>`)
    .join("")}</tr></thead>`;
  const body = model.rows
    .map(
      (row) =>
        `<tr><th class="data-rowhead">${row.index}</th>${row.cells
          .map((cell) => {
            const classes = [
              "data-cell",
              cell.ref === S.selectedRef ? "selected" : "",
              cell.formula ? "formula" : "",
              cell.errors.length ? "invalid" : "",
              typeof cell.value === "number" ? "number" : "",
            ]
              .filter(Boolean)
              .join(" ");
            const style = styleToCss(cell.style);
            const title = cell.errors.length
              ? ` title="${escapeHtml(cell.errors.join("; "))}"`
              : cell.formula
                ? ` title="${escapeHtml(cell.formula)}"`
                : "";
            return `<td class="${classes}" data-ref="${cell.ref}"${style ? ` style="${escapeHtml(style)}"` : ""}${title}>${escapeHtml(cell.display)}</td>`;
          })
          .join("")}</tr>`,
    )
    .join("");
  grid.innerHTML = head + `<tbody>${body}</tbody>`;
  grid.querySelectorAll("[data-ref]").forEach((cell) => {
    cell.addEventListener("click", () => selectCell(cell.dataset.ref));
    cell.addEventListener("dblclick", () => editInline(cell));
  });
  syncFormulaBar();
}

function selectedCell() {
  const current = sheet();
  return current?.cells?.[S.selectedRef] || { value: null, formula: null };
}

function selectCell(ref) {
  S.selectedRef = ref;
  renderGrid();
}

function syncFormulaBar() {
  const cell = selectedCell();
  $("data-selected-ref").textContent = S.workbook ? S.selectedRef : "—";
  $("data-formula-input").value = cell.formula ?? displayValue(cell.value);
}

function renderSheetTabs() {
  const tabs = $("data-sheet-tabs");
  tabs.innerHTML = (S.workbook?.sheets || [])
    .map(
      (entry) =>
        `<button role="tab" data-sheet="${escapeHtml(entry.name)}" class="${entry.name === S.sheetName ? "active" : ""}">${escapeHtml(entry.name)}</button>`,
    )
    .join("");
  tabs.querySelectorAll("[data-sheet]").forEach((button) =>
    button.addEventListener("click", () => {
      S.sheetName = button.dataset.sheet;
      S.selectedRef = "A1";
      renderAll();
    }),
  );
}

function fillSelect(id, options, keepValue = true) {
  const select = $(id);
  const previous = keepValue ? select.value : "";
  select.innerHTML =
    '<option value="">—</option>' +
    options.map((option) => `<option>${escapeHtml(option)}</option>`).join("");
  if (options.includes(previous)) select.value = previous;
}

function renderColumnPickers() {
  const columns = sheet() ? headerColumns(sheet()) : [];
  for (const id of ["data-sort-column", "data-filter-column", "data-chart-x", "data-chart-y"]) {
    fillSelect(id, columns);
  }
  if (columns.length >= 2 && !$("data-chart-y").value) {
    $("data-chart-x").value = columns[0];
    $("data-chart-y").value = columns[1];
  }
}

function renderValidation() {
  const errors = sheet()?.validationErrors || [];
  const el = $("data-validation");
  el.innerHTML = errors.length
    ? `<strong>Validation:</strong> ${errors
        .map((error) => `${escapeHtml(error.ref || "")} ${escapeHtml(error.message)}`)
        .join(" · ")}`
    : "";
}

/* ---------------- editing ---------------- */

async function commitCell(ref, value) {
  requireWorkbook();
  const payload = buildCellEditPayload(S.sheetName, ref, value);
  const data = await post(workbookPath("/cell"), payload);
  setWorkbook(data.workbook);
  note(`set ${ref}`);
}

function editInline(cellEl) {
  const ref = cellEl.dataset.ref;
  const cell = sheet()?.cells?.[ref] || {};
  const input = document.createElement("input");
  input.className = "data-cell-input";
  input.value = cell.formula ?? displayValue(cell.value);
  cellEl.textContent = "";
  cellEl.appendChild(input);
  input.focus();
  input.select();
  let done = false;
  const finish = (commit) => {
    if (done) return;
    done = true;
    if (commit) guard(() => commitCell(ref, input.value));
    else renderGrid();
  };
  input.addEventListener("keydown", (event) => {
    if (event.key === "Enter") finish(true);
    if (event.key === "Escape") finish(false);
    event.stopPropagation();
  });
  input.addEventListener("blur", () => finish(true));
}

async function structure(kind, action) {
  requireWorkbook();
  const parsed = parseCellRef(S.selectedRef) || { row: 1, column: 1 };
  const data = await post(workbookPath("/structure"), {
    sheet: S.sheetName,
    kind,
    action,
    index: kind === "row" ? parsed.row : parsed.column,
    count: 1,
  });
  setWorkbook(data.workbook);
  note(`${action} ${kind} at ${kind === "row" ? parsed.row : parsed.column}`);
}

/* ---------------- downloads ---------------- */

async function download(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: { "X-Studio-Token": token, ...(options.headers || {}) },
  });
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  const blob = await response.blob();
  const disposition = response.headers.get("content-disposition") || "";
  const filename = /filename="?([^";]+)"?/.exec(disposition)?.[1] || "download";
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
  note(`downloaded ${filename}`);
}

function chartSpecFromInputs() {
  return {
    type: $("data-chart-type").value,
    x: $("data-chart-x").value || null,
    y: $("data-chart-y").value || null,
    title: $("data-chart-title").value,
    theme: $("data-chart-theme").value || null,
  };
}

function reportPayload() {
  return buildReportPayload(S.sheetName, {
    title: $("data-report-title").value || S.workbook?.name || "Report",
    includeTable: $("data-report-table").checked,
    includeChart: $("data-report-chart").checked,
    includeKpis: $("data-report-kpis").checked,
    chart: chartSpecFromInputs(),
  });
}

/* ---------------- wiring ---------------- */

function syncAnalyticsFields() {
  const operation = $("data-analytics-op").value;
  document.querySelectorAll("[data-analytics-fields]").forEach((el) => {
    el.hidden = el.dataset.analyticsFields !== operation;
  });
}

export async function initData(context) {
  api = context.api;
  note = context.note || (() => {});
  token = context.token || "";
  if (started) return;
  started = true;

  $("data-refresh").addEventListener("click", () => guard(() => loadWorkbooks()));
  $("data-workbook-picker").addEventListener("change", (event) =>
    guard(() => openWorkbook(event.target.value)),
  );
  $("data-import-file").addEventListener("change", (event) => {
    const file = event.target.files?.[0];
    event.target.value = "";
    if (file) guard(() => importFile(file));
  });
  $("data-new-workbook").addEventListener("click", () =>
    guard(async () => {
      const name = $("data-new-name").value.trim() || "Workbook";
      const data = await post("/api/data/workbooks", { name });
      $("data-new-name").value = "";
      await loadWorkbooks(data.workbook.id);
    }),
  );
  $("data-delete-workbook").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      await api(workbookPath(), { method: "DELETE" });
      S.workbook = null;
      S.sheetName = null;
      await loadWorkbooks();
    }),
  );
  document.querySelectorAll("[data-data-export]").forEach((button) =>
    button.addEventListener("click", () =>
      guard(async () => {
        requireWorkbook();
        const params = new URLSearchParams({
          format: button.dataset.dataExport,
          sheet: S.sheetName || "",
        });
        await download(`${workbookPath("/export")}?${params}`);
      }),
    ),
  );

  $("data-formula-commit").addEventListener("click", () =>
    guard(() => commitCell(S.selectedRef, $("data-formula-input").value)),
  );
  $("data-formula-input").addEventListener("keydown", (event) => {
    if (event.key === "Enter") {
      guard(() => commitCell(S.selectedRef, event.target.value));
    }
  });
  $("data-add-sheet").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      const name = $("data-new-sheet").value.trim();
      if (!name) throw new Error("enter a sheet name first");
      const data = await post(workbookPath("/sheets"), { name });
      $("data-new-sheet").value = "";
      S.sheetName = name;
      setWorkbook(data.workbook);
    }),
  );
  $("data-delete-sheet").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      const data = await api(
        workbookPath(`/sheets/${encodeURIComponent(S.sheetName)}`),
        { method: "DELETE" },
      );
      S.sheetName = null;
      setWorkbook(data.workbook);
    }),
  );
  $("data-insert-row").addEventListener("click", () => guard(() => structure("row", "insert")));
  $("data-delete-row").addEventListener("click", () => guard(() => structure("row", "delete")));
  $("data-insert-col").addEventListener("click", () =>
    guard(() => structure("column", "insert")),
  );
  $("data-delete-col").addEventListener("click", () =>
    guard(() => structure("column", "delete")),
  );

  $("data-apply-table").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      const payload = buildTablePayload(S.sheetName, {
        sortColumn: $("data-sort-column").value,
        descending: $("data-sort-desc").checked,
        filterColumn: $("data-filter-column").value,
        filterOp: $("data-filter-op").value,
        filterValue: $("data-filter-value").value,
      });
      const data = await post(workbookPath("/table"), payload);
      $("data-table-result").innerHTML = resultTableHtml(data.table);
    }),
  );

  $("data-analytics-op").addEventListener("change", syncAnalyticsFields);
  syncAnalyticsFields();
  $("data-run-analytics").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      const payload = buildAnalyticsPayload(S.sheetName, $("data-analytics-op").value, {
        keys: $("data-groupby-keys").value,
        aggs: $("data-groupby-aggs").value,
        index: $("data-pivot-index").value.trim(),
        columns: $("data-pivot-columns").value.trim(),
        values: $("data-pivot-values").value.trim(),
        agg: $("data-pivot-agg").value,
        dsl: $("data-query-dsl").value,
      });
      const data = await post(workbookPath("/analytics"), payload);
      $("data-analytics-result").innerHTML = resultTableHtml(data.table);
    }),
  );

  $("data-run-chart").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      const data = await post(
        workbookPath("/chart"),
        buildChartPayload(S.sheetName, chartSpecFromInputs()),
      );
      $("data-chart-preview").innerHTML = data.svg || "";
    }),
  );

  $("data-report-preview-btn").addEventListener("click", () =>
    guard(async () => {
      requireWorkbook();
      const data = await post(workbookPath("/report"), reportPayload());
      const frame = $("data-report-preview");
      frame.hidden = false;
      frame.srcdoc = data.html;
    }),
  );
  document.querySelectorAll("[data-data-report]").forEach((button) =>
    button.addEventListener("click", () =>
      guard(async () => {
        requireWorkbook();
        await download(workbookPath("/report/download"), {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ ...reportPayload(), format: button.dataset.dataReport }),
        });
      }),
    ),
  );

  await guard(async () => {
    const info = await api("/api/data/info");
    if (!info.available) {
      banner("spanstack-data package is not installed on the backend; the Data view is unavailable.");
    }
    await loadWorkbooks();
  });
}
