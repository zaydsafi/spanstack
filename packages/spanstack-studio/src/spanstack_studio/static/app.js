// Spanstack Studio web UI — vanilla ESM against the studio backend APIs.
import {
  escapeHtml, flattenTree, fuzzyFilter, highlight, languageForPath,
  lineColAt, offsetOfLine, stripAnsi,
} from "./lib.js";
import { DEFAULT_LOCALE, applyLocale } from "./i18n.js";

const $ = (id) => document.getElementById(id);
const token = new URLSearchParams(location.search).get("token") || "";
const state = {
  tree: [], files: [], tabs: new Map(), active: null,
  breakpoints: new Map(), diagnostics: [], branch: "-",
  paletteMode: "files", paletteItems: [], paletteIndex: 0,
  completionItems: [], completionIndex: 0,
};

async function api(path, options = {}) {
  const res = await fetch(path, {
    ...options,
    headers: { "Content-Type": "application/json", "X-Studio-Token": token, ...(options.headers || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.error || `HTTP ${res.status}`);
  return data;
}
const post = (path, body) => api(path, { method: "POST", body: JSON.stringify(body || {}) });
function wsUrl(path) {
  const proto = location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${location.host}${path}?token=${encodeURIComponent(token)}`;
}
function note(message) { $("status-conn").textContent = message; }

/* ---------- explorer / tabs / editor ---------- */
async function loadTree() {
  const data = await api("/api/files/tree");
  state.tree = data.entries || [];
  state.files = flattenTree(state.tree);
  const render = (entries) => "<ul>" + entries.map((e) => e.type === "dir"
    ? `<li class="dir"><div class="node" data-dir="${escapeHtml(e.path)}">▸ ${escapeHtml(e.name)}</div>${render(e.children || [])}</li>`
    : `<li><div class="node ${e.path === state.active ? "selected" : ""}" data-file="${escapeHtml(e.path)}">${escapeHtml(e.name)}</div></li>`
  ).join("") + "</ul>";
  $("tree").innerHTML = render(state.tree) || '<p class="muted">Empty workspace</p>';
  $("tree").querySelectorAll("[data-file]").forEach((el) =>
    el.addEventListener("click", () => openFile(el.dataset.file)));
  $("tree").querySelectorAll("[data-dir]").forEach((el) =>
    el.addEventListener("click", () => {
      const ul = el.parentElement.querySelector("ul");
      if (ul) ul.hidden = !ul.hidden;
    }));
}

async function openFile(path, line = null) {
  if (!state.tabs.has(path)) {
    const data = await api(`/api/files/read?path=${encodeURIComponent(path)}`);
    state.tabs.set(path, {
      path, content: data.binary ? "" : (data.content ?? ""),
      language: data.language || languageForPath(path),
      binary: !!data.binary, dirty: false,
    });
  }
  state.active = path;
  renderTabs(); showActive();
  if (line) gotoLine(line);
  refreshDiagnostics();
}

function renderTabs() {
  $("tabs").innerHTML = [...state.tabs.values()].map((t) =>
    `<div class="tab ${t.path === state.active ? "active" : ""} ${t.dirty ? "dirty" : ""}" data-tab="${escapeHtml(t.path)}">${escapeHtml(t.path.split("/").pop())}<span class="close" data-close="${escapeHtml(t.path)}">×</span></div>`
  ).join("");
  $("tabs").querySelectorAll("[data-tab]").forEach((el) =>
    el.addEventListener("click", (ev) => {
      if (ev.target.dataset.close) {
        state.tabs.delete(ev.target.dataset.close);
        if (state.active === ev.target.dataset.close) state.active = [...state.tabs.keys()][0] || null;
        renderTabs(); showActive();
      } else { state.active = el.dataset.tab; renderTabs(); showActive(); refreshDiagnostics(); }
    }));
}

function activeTab() { return state.tabs.get(state.active); }

function showActive() {
  const tab = activeTab();
  const editor = $("editor");
  editor.value = tab ? (tab.binary ? "(binary file)" : tab.content) : "";
  editor.disabled = !tab || tab.binary;
  $("status-file").textContent = tab ? tab.path : "No file";
  $("status-lang").textContent = tab ? tab.language : "text";
  syncEditor();
}

function syncEditor() {
  const tab = activeTab();
  const editor = $("editor");
  if (tab && !tab.binary) tab.content = editor.value;
  $("highlight").firstElementChild.innerHTML =
    highlight(editor.value, tab ? tab.language : "text");
  const lines = editor.value.split("\n").length;
  const bps = state.breakpoints.get(state.active) || new Set();
  const current = state.debugLine && state.debugPath === state.active ? state.debugLine : 0;
  $("gutter").innerHTML = Array.from({ length: lines }, (_, i) => {
    const n = i + 1;
    return `<div class="ln ${bps.has(n) ? "bp" : ""} ${n === current ? "current" : ""}" data-line="${n}">${n}</div>`;
  }).join("");
  $("gutter").querySelectorAll(".ln").forEach((el) =>
    el.addEventListener("click", () => toggleBreakpoint(Number(el.dataset.line))));
  syncScroll(); updateCursor();
}

function syncScroll() {
  const editor = $("editor");
  $("highlight").scrollTop = editor.scrollTop;
  $("highlight").scrollLeft = editor.scrollLeft;
  $("gutter").scrollTop = editor.scrollTop;
}

function updateCursor() {
  const editor = $("editor");
  const { line, column } = lineColAt(editor.value, editor.selectionStart || 0);
  $("status-cursor").textContent = `Ln ${line}, Col ${column}`;
}

function gotoLine(line) {
  const editor = $("editor");
  const offset = offsetOfLine(editor.value, line);
  editor.focus();
  editor.setSelectionRange(offset, offset);
  editor.scrollTop = Math.max(0, (line - 4) * 21);
  syncScroll(); updateCursor();
}

function toggleBreakpoint(line) {
  if (!state.active) return;
  const set = state.breakpoints.get(state.active) || new Set();
  if (set.has(line)) set.delete(line); else set.add(line);
  state.breakpoints.set(state.active, set);
  syncEditor();
  if (debugSocket?.readyState === WebSocket.OPEN) {
    debugSocket.send(JSON.stringify({ type: "setBreakpoints", breakpoints: [...set] }));
  }
}

async function saveActive() {
  const tab = activeTab();
  if (!tab || tab.binary) return;
  await post("/api/files/write", { path: tab.path, content: $("editor").value });
  tab.dirty = false; renderTabs(); note(`saved ${tab.path}`);
  refreshDiagnostics(); loadTree();
}

async function refreshDiagnostics() {
  const tab = activeTab();
  if (!tab || tab.binary) { state.diagnostics = []; renderProblems(); return; }
  try {
    const data = await post("/api/editor/diagnostics", { path: tab.path, content: $("editor").value });
    state.diagnostics = data.diagnostics || [];
  } catch { state.diagnostics = []; }
  renderProblems();
}

function renderProblems() {
  const count = state.diagnostics.length;
  $("problems-count").textContent = count ? `(${count})` : "";
  $("status-diag").textContent = count ? `⚠ ${count} problem${count === 1 ? "" : "s"}` : "✓ 0 problems";
  $("problems").innerHTML = state.diagnostics.map((d) =>
    `<div class="item" data-line="${d.line}"><span class="sev-${escapeHtml(d.severity)}">${escapeHtml(d.severity)}</span> ${escapeHtml(state.active || "")}:${d.line}:${d.column} — ${escapeHtml(d.message)} <span class="muted">${escapeHtml(d.source || "")}</span></div>`
  ).join("") || '<p class="muted">No problems in the active file.</p>';
  $("problems").querySelectorAll("[data-line]").forEach((el) =>
    el.addEventListener("click", () => gotoLine(Number(el.dataset.line))));
}

/* ---------- search ---------- */
function searchOptions() {
  return {
    q: $("search-q").value, regex: $("search-regex").checked ? 1 : 0,
    case: $("search-case").checked ? 1 : 0, word: $("search-word").checked ? 1 : 0,
  };
}
async function runSearch() {
  const o = searchOptions();
  const qs = new URLSearchParams(o).toString();
  const data = await api(`/api/search?${qs}`);
  $("search-results").innerHTML = (data.matches || []).map((m) =>
    `<div class="item" data-path="${escapeHtml(m.path)}" data-line="${m.line}">${escapeHtml(m.path)}:${m.line} <span class="muted">${escapeHtml(m.text.trim())}</span></div>`
  ).join("") || '<p class="muted">No matches.</p>';
  $("search-results").querySelectorAll("[data-path]").forEach((el) =>
    el.addEventListener("click", () => openFile(el.dataset.path, Number(el.dataset.line))));
}

/* ---------- git ---------- */
async function refreshGit() {
  try {
    const s = await api("/api/git/status");
    state.branch = s.branch || "-";
    $("status-branch").textContent = `⎇ ${state.branch}` +
      (s.ahead || s.behind ? ` ↑${s.ahead || 0} ↓${s.behind || 0}` : "");
    $("git-branch").textContent = `Branch ${state.branch}`;
    const row = (e, staged) =>
      `<div class="item">${escapeHtml(e.status)} ${escapeHtml(e.path)}<span class="actions">` +
      `<button data-diff="${escapeHtml(e.path)}" data-staged="${staged ? 1 : 0}">diff</button>` +
      (staged
        ? `<button data-unstage="${escapeHtml(e.path)}">unstage</button>`
        : `<button data-stage="${escapeHtml(e.path)}">stage</button>`) +
      `</span></div>`;
    $("git-status").innerHTML =
      "<div class='muted'>Staged</div>" + (s.staged.map((e) => row(e, true)).join("") || "<p class='muted'>none</p>") +
      "<div class='muted'>Changes</div>" + (s.unstaged.map((e) => row(e, false)).join("") || "<p class='muted'>none</p>") +
      "<div class='muted'>Untracked</div>" + (s.untracked.map((e) => row(e, false)).join("") || "<p class='muted'>none</p>");
    $("git-status").querySelectorAll("[data-stage]").forEach((b) =>
      b.addEventListener("click", async () => { await post("/api/git/stage", { paths: [b.dataset.stage] }); refreshGit(); }));
    $("git-status").querySelectorAll("[data-unstage]").forEach((b) =>
      b.addEventListener("click", async () => { await post("/api/git/unstage", { paths: [b.dataset.unstage] }); refreshGit(); }));
    $("git-status").querySelectorAll("[data-diff]").forEach((b) =>
      b.addEventListener("click", () => showDiff(b.dataset.diff, b.dataset.staged === "1")));
    const branches = await api("/api/git/branches");
    $("git-branches").innerHTML = (branches.branches || []).map((b) =>
      `<div class="item" data-branch="${escapeHtml(b.name)}">${b.current ? "● " : ""}${escapeHtml(b.name)}</div>`).join("");
    $("git-branches").querySelectorAll("[data-branch]").forEach((el) =>
      el.addEventListener("click", async () => { await post("/api/git/switch", { name: el.dataset.branch }); refreshGit(); loadTree(); }));
    const log = await api("/api/git/log?limit=10");
    $("git-log").innerHTML = (log.commits || []).map((c) =>
      `<div class="item">${escapeHtml(c.short)} ${escapeHtml(c.subject)} <span class="muted">${escapeHtml(c.author)}</span></div>`).join("");
  } catch (err) {
    $("git-status").innerHTML = `<p class="muted">${escapeHtml(err.message)}</p>`;
    $("status-branch").textContent = "⎇ no repo";
  }
}

async function showDiff(path, staged) {
  const data = await api(`/api/git/diff?path=${encodeURIComponent(path)}&staged=${staged ? 1 : 0}`);
  $("diff-title").textContent = `Diff — ${path}${staged ? " (staged)" : ""}`;
  $("diff-body").innerHTML = (data.diff || "(no diff)").split("\n").map((line) =>
    `<span class="${line.startsWith("+") ? "add" : line.startsWith("-") ? "del" : ""}">${escapeHtml(line)}</span>`
  ).join("\n");
  $("diff-view").hidden = false;
}

/* ---------- terminal / logs / tasks / events ---------- */
let terminalSocket = null;
function connectTerminal() {
  terminalSocket?.close();
  terminalSocket = new WebSocket(wsUrl("/ws/terminal"));
  terminalSocket.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "output") appendTerm(msg.data);
      if (msg.type === "exit") appendTerm(`\n[process exited: ${msg.code}]\n`);
    } catch { appendTerm(ev.data); }
  };
  terminalSocket.onopen = () => note("terminal connected");
}
function appendTerm(text) {
  const out = $("terminal-out");
  out.textContent = (out.textContent + stripAnsi(text)).slice(-60000);
  out.parentElement.scrollTop = out.parentElement.scrollHeight;
}

async function refreshLogs() {
  const qs = new URLSearchParams({
    level: $("log-level").value, q: $("log-q").value, limit: 200,
  }).toString();
  const data = await api(`/api/logs?${qs}`);
  $("logs-out").textContent = (data.logs || [])
    .map((l) => `${l.ts} [${l.level}] ${l.source}: ${l.message}`).join("\n");
}

function connectEvents() {
  const socket = new WebSocket(wsUrl("/ws/events"));
  socket.onopen = () => note("connected");
  socket.onclose = () => { note("events disconnected — retrying"); setTimeout(connectEvents, 3000); };
  socket.onmessage = (ev) => {
    try {
      const msg = JSON.parse(ev.data);
      if (msg.type === "file") loadTree();
      if (msg.type === "log") refreshLogs();
      if (msg.type === "task") {
        $("tasks-out").textContent =
          `${msg.task.preset || msg.task.argv?.join(" ")} — ${msg.task.status}` +
          (msg.task.exit_code != null ? ` (exit ${msg.task.exit_code})` : "") +
          `\n${msg.task.output || ""}`;
      }
    } catch { /* ignore */ }
  };
}

/* ---------- debugger ---------- */
let debugSocket = null;
function debugSend(type, extra = {}) {
  if (!debugSocket || debugSocket.readyState !== WebSocket.OPEN) {
    debugSocket = new WebSocket(wsUrl("/ws/debug"));
    debugSocket.onmessage = onDebugMessage;
    debugSocket.onopen = () => debugSocket.send(JSON.stringify({ type, ...extra }));
  } else {
    debugSocket.send(JSON.stringify({ type, ...extra }));
  }
}
function onDebugMessage(ev) {
  const msg = JSON.parse(ev.data);
  if (msg.type === "stopped") {
    state.debugLine = msg.line; state.debugPath = msg.path;
    $("dbg-state").textContent = `Stopped (${msg.reason}) at ${msg.path}:${msg.line}`;
    $("dbg-stack").innerHTML = (msg.stack || []).map((f) =>
      `<div class="item">${escapeHtml(f.function || f.name || "?")} — ${escapeHtml(f.path || f.file || "")}:${f.line}</div>`).join("");
    $("dbg-locals").innerHTML = Object.entries(msg.locals || {}).map(([k, v]) =>
      `<div class="item"><strong>${escapeHtml(k)}</strong> = ${escapeHtml(String(v))}</div>`).join("");
    if (msg.path && msg.path !== state.active) openFile(msg.path, msg.line);
    else { gotoLine(msg.line); syncEditor(); }
  } else if (msg.type === "output") {
    $("dbg-output").textContent += msg.data;
  } else if (msg.type === "evaluateResult") {
    $("dbg-output").textContent += `= ${msg.result}\n`;
  } else if (msg.type === "terminated") {
    $("dbg-state").textContent = `Terminated (${msg.reason || "completed"})`;
    state.debugLine = 0; syncEditor();
  } else if (msg.type === "error") {
    $("dbg-state").textContent = `Error: ${msg.message}`;
  }
}

/* ---------- palette / completion ---------- */
const COMMANDS = [
  ["Save file", () => saveActive()],
  ["Format document", formatActive],
  ["Go to definition (F12)", gotoDefinition],
  ["Refresh explorer", () => loadTree()],
  ["Refresh git", () => refreshGit()],
  ["Run tests", () => runTask("test")],
  ["Toggle panel", () => $("panel").classList.toggle("collapsed")],
  ["New file", newFile],
  ["Open visual builder", () => switchView("visual")],
  ["Open data view", () => switchView("data")],
  ["Open marketplace", () => switchView("marketplace")],
];
function openPalette(mode) {
  state.paletteMode = mode;
  $("palette").hidden = false;
  $("palette-input").value = "";
  $("palette-input").placeholder = mode === "files" ? "Quick open file…" : "Type a command…";
  renderPalette("");
  $("palette-input").focus();
}
function renderPalette(query) {
  const source = state.paletteMode === "files" ? state.files : COMMANDS.map(([name]) => name);
  state.paletteItems = fuzzyFilter(query, source);
  state.paletteIndex = 0;
  $("palette-list").innerHTML = state.paletteItems.map((item, i) =>
    `<div class="item ${i === 0 ? "selected" : ""}" data-index="${i}">${escapeHtml(item)}</div>`).join("");
  $("palette-list").querySelectorAll("[data-index]").forEach((el) =>
    el.addEventListener("click", () => choosePalette(Number(el.dataset.index))));
}
function choosePalette(index) {
  const item = state.paletteItems[index];
  $("palette").hidden = true;
  if (!item) return;
  if (state.paletteMode === "files") openFile(item);
  else COMMANDS.find(([name]) => name === item)?.[1]();
}

async function formatActive() {
  const tab = activeTab();
  if (!tab) return;
  const data = await post("/api/editor/format", { path: tab.path, content: $("editor").value });
  $("editor").value = data.content;
  tab.dirty = true; renderTabs(); syncEditor();
}
async function gotoDefinition() {
  const tab = activeTab();
  if (!tab) return;
  const { line, column } = lineColAt($("editor").value, $("editor").selectionStart);
  const data = await post("/api/editor/definition",
    { path: tab.path, content: $("editor").value, line, column });
  const loc = (data.locations || [])[0];
  if (loc) openFile(loc.path, loc.line);
  else note("no definition found");
}
async function showCompletion() {
  const tab = activeTab();
  if (!tab) return;
  const editor = $("editor");
  const { line, column } = lineColAt(editor.value, editor.selectionStart);
  const data = await post("/api/editor/completion",
    { path: tab.path, content: editor.value, line, column });
  state.completionItems = data.items || [];
  state.completionIndex = 0;
  const box = $("completion");
  box.innerHTML = state.completionItems.map((item, i) =>
    `<div class="item ${i === 0 ? "selected" : ""}" data-index="${i}">${escapeHtml(item.label)} <span class="muted">${escapeHtml(item.kind || "")} ${escapeHtml(item.detail || "")}</span></div>`).join("");
  box.hidden = !state.completionItems.length;
  const rect = editor.getBoundingClientRect();
  box.style.left = `${rect.left + 60}px`;
  box.style.top = `${rect.top + 40}px`;
  box.querySelectorAll("[data-index]").forEach((el) =>
    el.addEventListener("click", () => insertCompletion(Number(el.dataset.index))));
}
function insertCompletion(index) {
  const item = state.completionItems[index];
  $("completion").hidden = true;
  if (!item) return;
  const editor = $("editor");
  const before = editor.value.slice(0, editor.selectionStart);
  const word = before.match(/[\w$]*$/)[0];
  const start = editor.selectionStart - word.length;
  editor.setRangeText(item.label, start, editor.selectionStart, "end");
  editor.focus(); syncEditor();
}
async function newFile() {
  const path = prompt("New file path (workspace-relative):");
  if (!path) return;
  await post("/api/files/create", { path, content: "" });
  await loadTree(); openFile(path);
}
async function runTask(preset) {
  showPanel("tasks");
  const task = await post("/api/tasks/run", { preset });
  $("tasks-out").textContent = `${preset} — ${task.status}…`;
  const poll = async () => {
    const data = await api(`/api/tasks/${task.id}`);
    $("tasks-out").textContent =
      `${preset} — ${data.status}${data.exit_code != null ? ` (exit ${data.exit_code})` : ""}\n${data.output || ""}`;
    if (data.status === "running") setTimeout(poll, 800);
  };
  poll();
}
function showPanel(name) {
  document.querySelectorAll("#panel-tabs [data-panel]").forEach((b) =>
    b.classList.toggle("active", b.dataset.panel === name));
  document.querySelectorAll(".panel-body").forEach((b) =>
    b.classList.toggle("active", b.id === `panel-${name}`));
  $("panel").classList.remove("collapsed");
}

/* ---------- wiring ---------- */
let visualInit = null;
function showVisual() {
  // Lazy-load the visual builder so a missing /api/visual backend (or a
  // load error) never breaks Studio startup.
  if (!visualInit) {
    visualInit = import("./visual.js")
      .then((mod) => mod.initVisual({ api, note, token }))
      .catch((err) => note(`visual builder failed to load: ${err.message}`));
  }
  return visualInit;
}
let dataInit = null;
function showData() {
  // Lazy-load the Data view so a missing /api/data backend (or a load
  // error) never breaks Studio startup.
  if (!dataInit) {
    dataInit = import("./data.js")
      .then((mod) => mod.initData({ api, note, token }))
      .catch((err) => note(`data view failed to load: ${err.message}`));
  }
  return dataInit;
}
let marketplaceInit = null;
function showMarketplace() {
  // Lazy-load the Marketplace view so a missing /api/marketplace backend
  // (or a load error) never breaks Studio startup.
  if (!marketplaceInit) {
    marketplaceInit = import("./marketplace.js")
      .then((mod) => mod.initMarketplace({ api, note, token }))
      .catch((err) => note(`marketplace failed to load: ${err.message}`));
  }
  return marketplaceInit;
}
function switchView(name) {
  document.querySelectorAll("#activitybar [data-view]").forEach((b) =>
    b.classList.toggle("active", b.dataset.view === name));
  const visual = name === "visual";
  const data = name === "data";
  const marketplace = name === "marketplace";
  $("visual-area").hidden = !visual;
  $("data-area").hidden = !data;
  $("marketplace-area").hidden = !marketplace;
  $("sidebar").hidden = visual || data || marketplace;
  $("editor-area").hidden = visual || data || marketplace;
  if (!visual && !data && !marketplace) {
    document.querySelectorAll(".view").forEach((v) =>
      v.classList.toggle("active", v.id === `view-${name}`));
  }
  if (name === "git") refreshGit();
  if (visual) showVisual();
  if (data) showData();
  if (marketplace) showMarketplace();
}
document.querySelectorAll("#activitybar [data-view]").forEach((btn) =>
  btn.addEventListener("click", () => switchView(btn.dataset.view)));
document.querySelectorAll("#panel-tabs [data-panel]").forEach((btn) =>
  btn.addEventListener("click", () => showPanel(btn.dataset.panel)));
$("btn-panel-toggle").addEventListener("click", () => $("panel").classList.toggle("collapsed"));
$("btn-save").addEventListener("click", saveActive);
$("btn-quickopen").addEventListener("click", () => openPalette("files"));
$("btn-commands").addEventListener("click", () => openPalette("commands"));
$("btn-new-file").addEventListener("click", newFile);
$("btn-refresh-tree").addEventListener("click", loadTree);
$("btn-search").addEventListener("click", runSearch);
$("btn-replace").addEventListener("click", async () => {
  const o = searchOptions();
  const data = await post("/api/search/replace", {
    ...o, regex: !!o.regex, case: !!o.case, word: !!o.word,
    replacement: $("search-replacement").value, dry_run: false,
  });
  note(`replaced ${data.replacements} in ${data.files_changed} files`);
  runSearch(); if (state.active) openFile(state.active);
});
$("btn-search-undo").addEventListener("click", async () => {
  const data = await post("/api/search/undo");
  note(data.ok ? "replace undone" : "nothing to undo");
});
$("btn-git-refresh").addEventListener("click", refreshGit);
$("btn-git-commit").addEventListener("click", async () => {
  try {
    const data = await post("/api/git/commit", { message: $("git-message").value });
    note(`committed ${data.commit || ""}`); $("git-message").value = ""; refreshGit();
  } catch (err) { note(err.message); }
});
$("btn-diff-close").addEventListener("click", () => { $("diff-view").hidden = true; });
$("terminal-in").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    terminalSocket?.send(JSON.stringify({ type: "input", data: `${ev.target.value}\n` }));
    ev.target.value = "";
  }
});
$("btn-terminal-ctrlc").addEventListener("click", () =>
  terminalSocket?.send(JSON.stringify({ type: "input", data: "\x03" })));
$("btn-terminal-restart").addEventListener("click", () => { $("terminal-out").textContent = ""; connectTerminal(); });
$("btn-logs-refresh").addEventListener("click", refreshLogs);
document.querySelectorAll("[data-task]").forEach((b) =>
  b.addEventListener("click", () => runTask(b.dataset.task)));
$("dbg-launch").addEventListener("click", () => {
  if (!state.active) return note("open a .spans file first");
  $("dbg-output").textContent = "";
  debugSend("launch", {
    path: state.active,
    breakpoints: [...(state.breakpoints.get(state.active) || [])],
  });
  $("dbg-state").textContent = "Running…";
});
$("dbg-continue").addEventListener("click", () => debugSend("continue"));
$("dbg-over").addEventListener("click", () => debugSend("stepOver"));
$("dbg-into").addEventListener("click", () => debugSend("stepInto"));
$("dbg-out").addEventListener("click", () => debugSend("stepOut"));
$("dbg-pause").addEventListener("click", () => debugSend("pause"));
$("dbg-stop").addEventListener("click", () => debugSend("stop"));
$("dbg-eval").addEventListener("click", () =>
  debugSend("evaluate", { expr: $("dbg-expr").value }));
$("locale-switcher").addEventListener("change", (ev) => applyLocale(ev.target.value));
applyLocale(DEFAULT_LOCALE); // global default: English, dir=ltr
$("btn-settings-save").addEventListener("click", async () => {
  const settings = { theme: $("set-theme").value, fontSize: Number($("set-font").value),
    locale: $("locale-switcher").value };
  await api("/api/settings", { method: "PUT", body: JSON.stringify({ settings }) });
  applySettings(settings); note("settings saved");
});
function applySettings(settings) {
  applyLocale(settings.locale || DEFAULT_LOCALE);
  if (settings.theme) { document.documentElement.dataset.theme = settings.theme; $("set-theme").value = settings.theme; }
  if (settings.fontSize) {
    document.documentElement.style.setProperty("--editor-font", `${settings.fontSize}px`);
    $("set-font").value = settings.fontSize;
  }
}

const editor = $("editor");
editor.addEventListener("input", () => {
  const tab = activeTab();
  if (tab) { tab.dirty = true; renderTabs(); }
  syncEditor();
});
editor.addEventListener("scroll", syncScroll);
editor.addEventListener("click", updateCursor);
editor.addEventListener("keyup", updateCursor);
editor.addEventListener("keydown", (ev) => {
  if (ev.key === "Tab") {
    ev.preventDefault();
    editor.setRangeText("    ", editor.selectionStart, editor.selectionEnd, "end");
    syncEditor();
  }
});
$("palette-input").addEventListener("input", (ev) => renderPalette(ev.target.value));
$("palette-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") choosePalette(state.paletteIndex);
  if (ev.key === "Escape") $("palette").hidden = true;
  if (ev.key === "ArrowDown" || ev.key === "ArrowUp") {
    ev.preventDefault();
    state.paletteIndex = Math.max(0, Math.min(state.paletteItems.length - 1,
      state.paletteIndex + (ev.key === "ArrowDown" ? 1 : -1)));
    $("palette-list").querySelectorAll(".item").forEach((el, i) =>
      el.classList.toggle("selected", i === state.paletteIndex));
  }
});
document.addEventListener("keydown", (ev) => {
  const mod = ev.ctrlKey || ev.metaKey;
  if (mod && ev.key.toLowerCase() === "p" && ev.shiftKey) { ev.preventDefault(); openPalette("commands"); }
  else if (mod && ev.key.toLowerCase() === "p") { ev.preventDefault(); openPalette("files"); }
  else if (mod && ev.key.toLowerCase() === "s") { ev.preventDefault(); saveActive(); }
  else if (mod && ev.key === "`") { ev.preventDefault(); $("panel").classList.toggle("collapsed"); }
  else if (mod && ev.key === " ") { ev.preventDefault(); showCompletion(); }
  else if (ev.key === "F12") { ev.preventDefault(); gotoDefinition(); }
  else if (ev.key === "Escape") { $("palette").hidden = true; $("completion").hidden = true; }
});

/* ---------- boot ---------- */
(async () => {
  try {
    const info = await api("/api/studio/info");
    $("workspace-name").textContent = `${info.name} · ${info.workspace} · v${info.version}`;
    const { settings } = await api("/api/settings");
    applySettings(settings || {});
    await loadTree();
    await refreshGit();
    await refreshLogs();
    connectTerminal();
    connectEvents();
    note("connected");
  } catch (err) {
    note(`error: ${err.message} — open the URL printed by 'spanstack studio' (it carries the token)`);
  }
})();
