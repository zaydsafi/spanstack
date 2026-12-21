// Spanstack Studio — Visual Development builder UI (Milestone 8, Part B).
// Lazy-loaded by app.js the first time the Visual view is opened, so a
// missing visual backend never breaks Studio startup. Vanilla ESM, no deps.
// Talks to /api/visual/* (see visual-model.js for the project schema).
import {
  BREAKPOINTS, FALLBACK_COMPONENTS, FALLBACK_THEMES, History, addNode,
  blankPage, blankProject, clone, createNode, duplicateNode, effectiveStyles,
  escapeHtml, findNode, findParent, flattenTokenList, indentNode, moveNode,
  moveSibling, normalizeCatalog, normalizeProject,
  normalizeProjectList, nodePath, outdentNode, reid, removeNode,
  renderDocument, isDarkTheme, setToken, styleLayer, uid, unwrap, updateNode, walkNodes,
} from "./visual-model.js";

const $ = (id) => document.getElementById(id);
const CONTAINER_TYPES = new Set(["page", "container", "section", "row", "column",
  "grid", "card", "form", "navbar", "header", "footer", "main", "aside", "list", "table"]);
const DRAG_TYPE = "application/x-spanstack-visual";

let api = null;       // (path, options) => Promise<json>, throws on HTTP error
let note = () => {};
let token = "";
let started = false;

const S = {
  loaded: false, localMode: false, catalog: [], blocks: [], themes: [],
  projects: [], project: null, pageId: null, selectedId: null,
  breakpoint: "desktop", customWidth: null, zoom: 1, preview: false,
  history: new History(50), collapsed: new Set(), scrollY: 0,
  saveTimer: null, canvasTimer: null, lastCoalesce: { key: null, at: 0 },
  dragPayload: null, codeFiles: [], assets: [],
};

const catalogMap = () => new Map(S.catalog.map((c) => [c.type, c]));
const page = () => S.project?.pages.find((p) => p.id === S.pageId)
  || S.project?.pages[0] || null;
const root = () => page()?.root || null;
const selected = () => (root() && S.selectedId ? findNode(root(), S.selectedId) : null);
const isContainer = (node) => !!node && (CONTAINER_TYPES.has(node.type)
  || catalogMap().get(node.type)?.container || (node.children?.length > 0));

function vapi(path, options = {}) { return api(path, options); }
const post = (path, body) => vapi(path, { method: "POST", body: JSON.stringify(body || {}) });
const put = (path, body) => vapi(path, { method: "PUT", body: JSON.stringify(body || {}) });

/* ---------------- state commits / autosave ---------------- */

function commit(mutator, opts = {}) {
  if (!S.project) return;
  const next = clone(S.project);
  mutator(next);
  S.project = next;
  const now = Date.now();
  if (opts.coalesce && S.lastCoalesce.key === opts.coalesce
      && now - S.lastCoalesce.at < 900) {
    S.history.replace(S.project);
  } else {
    S.history.push(S.project);
  }
  S.lastCoalesce = { key: opts.coalesce || null, at: now };
  renderAfterCommit(opts);
  scheduleSave();
}

function commitRoot(newRoot, opts = {}) {
  if (!newRoot || newRoot === root()) return;
  commit((p) => {
    const pg = p.pages.find((x) => x.id === page().id);
    if (pg) pg.root = newRoot;
  }, opts);
}

function renderAfterCommit(opts = {}) {
  renderPages();
  renderPalette();
  renderLayers();
  renderBreadcrumb();
  renderToolbar();
  if (opts.deferCanvas) scheduleCanvas(); else renderCanvas();
  if (!opts.skipInspector) renderInspector();
  if (!opts.skipTheme && $("visual-tab-theme").classList.contains("active")) renderTheme();
}

function renderAll() {
  renderProjects(); renderPages(); renderPalette(); renderLayers();
  renderBreadcrumb(); renderToolbar(); renderCanvas(); renderInspector();
  renderTheme(); renderCode(); renderAssets();
  if ($("visual-tab-history").classList.contains("active")) renderHistory();
}

function setSaveState(text) { $("visual-save-state").textContent = text; }

function scheduleSave() {
  if (!S.project) return;
  if (S.localMode || !S.project.id) { setSaveState("Local only — not saved to server"); return; }
  setSaveState("Unsaved changes…");
  clearTimeout(S.saveTimer);
  S.saveTimer = setTimeout(saveNow, 800);
}

async function saveNow() {
  if (!S.project || S.localMode || !S.project.id) return false;
  clearTimeout(S.saveTimer);
  setSaveState("Saving…");
  try {
    await put(`/api/visual/projects/${encodeURIComponent(S.project.id)}`, S.project);
    setSaveState(`Saved ${new Date().toLocaleTimeString()}`);
    return true;
  } catch (err) {
    setSaveState(`Save error: ${err.message}`);
    return false;
  }
}

function scheduleCanvas() {
  clearTimeout(S.canvasTimer);
  S.canvasTimer = setTimeout(renderCanvas, 160);
}

function setProject(project, { local = false } = {}) {
  S.project = project;
  S.localMode = local;
  S.pageId = project?.pages[0]?.id || null;
  S.selectedId = project?.pages[0]?.root?.id || null;
  S.collapsed = new Set();
  S.scrollY = 0;
  if (project) S.history.reset(project);
  setSaveState(local ? "Local only — not saved to server" : "");
  renderAll();
  loadAssets();
}

/* ---------------- loading / error state ---------------- */

function showBanner(html, actions = []) {
  const banner = $("visual-banner");
  banner.innerHTML = html;
  for (const [label, fn] of actions) {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.addEventListener("click", fn);
    banner.appendChild(btn);
  }
  banner.hidden = false;
}
function hideBanner() { $("visual-banner").hidden = true; }

async function loadAll() {
  try {
    const catalog = normalizeCatalog(await vapi("/api/visual/components"));
    S.catalog = catalog.components.length ? catalog.components : FALLBACK_COMPONENTS;
    S.blocks = catalog.blocks;
    S.themes = catalog.themes.length ? catalog.themes : FALLBACK_THEMES;
    S.projects = normalizeProjectList(await vapi("/api/visual/projects"));
    S.loaded = true;
    hideBanner();
    renderProjects(); renderPalette(); renderTheme(); renderCode();
    if (!S.project && S.projects.length) await openProject(S.projects[0].id);
    else renderAll();
  } catch (err) {
    S.catalog = FALLBACK_COMPONENTS;
    S.themes = FALLBACK_THEMES;
    showBanner(
      `<strong>Visual API unavailable</strong> (${escapeHtml(err.message)}). ` +
      `The /api/visual endpoints may not be running yet. You can retry, or ` +
      `design locally — local work is not saved to the server and code ` +
      `generation/export need the API.`,
      [["Retry", loadAll], ["Continue locally", () => {
        hideBanner();
        S.loaded = true;
        setProject(blankProject("Local project", "landing"), { local: true });
      }]],
    );
    renderProjects(); renderPalette(); renderTheme(); renderCode();
  }
}

async function refreshProjects() {
  if (S.localMode) return;
  try {
    S.projects = normalizeProjectList(await vapi("/api/visual/projects"));
    renderProjects();
  } catch { /* keep last known list */ }
}

async function openProject(id) {
  try {
    const project = normalizeProject(
      await vapi(`/api/visual/projects/${encodeURIComponent(id)}`));
    if (!project) throw new Error("empty project response");
    project.id = project.id || id;
    setProject(project);
    note(`visual: opened ${project.name}`);
  } catch (err) {
    showBanner(`Could not open project: ${escapeHtml(err.message)}`,
      [["Retry", () => openProject(id)]]);
  }
}

async function createProject(template) {
  const name = prompt("Project name:", template === "landing" ? "Landing page" : "Untitled project");
  if (!name) return;
  if (S.localMode) { setProject(blankProject(name, template), { local: true }); return; }
  try {
    const created = normalizeProject(await post("/api/visual/projects", { name, template }));
    if (created?.id && created.pages?.length) {
      await refreshProjects();
      setProject(created);
      return;
    }
    if (created?.id) { await refreshProjects(); await openProject(created.id); return; }
    await refreshProjects();
    const match = S.projects.find((p) => p.name === name) || S.projects[0];
    if (match) await openProject(match.id);
    else throw new Error("create returned no project");
  } catch (err) {
    showBanner(`Create failed (${escapeHtml(err.message)}). Working locally instead.`,
      [["Dismiss", hideBanner]]);
    setProject(blankProject(name, template), { local: true });
  }
}

/* ---------------- projects / pages panels ---------------- */

function renderProjects() {
  const box = $("visual-projects");
  if (!S.projects.length) {
    box.innerHTML = `<p class="muted">${S.localMode
      ? "Local mode — projects are not stored on the server."
      : "No visual projects yet. Create a blank or landing project."}</p>`;
    return;
  }
  box.innerHTML = S.projects.map((p) =>
    `<div class="item ${S.project?.id === p.id ? "selected" : ""}" data-project="${escapeHtml(p.id)}">` +
    `${escapeHtml(p.name)}${p.updatedAt ? ` <span class="muted">${escapeHtml(String(p.updatedAt).slice(0, 10))}</span>` : ""}</div>`,
  ).join("");
  box.querySelectorAll("[data-project]").forEach((el) =>
    el.addEventListener("click", async () => { await saveNow(); openProject(el.dataset.project); }));
}

function renderPages() {
  const box = $("visual-pages");
  if (!S.project) { box.innerHTML = '<p class="muted">No project open.</p>'; return; }
  box.innerHTML = S.project.pages.map((p) =>
    `<div class="item ${p.id === page()?.id ? "selected" : ""}" data-page="${escapeHtml(p.id)}">` +
    `${escapeHtml(p.name)} <span class="muted">${escapeHtml(p.route)}</span>` +
    `<span class="actions"><button data-page-rename="${escapeHtml(p.id)}" title="Rename / route">✎</button>` +
    `<button data-page-delete="${escapeHtml(p.id)}" title="Delete page">×</button></span></div>`,
  ).join("");
  box.querySelectorAll("[data-page]").forEach((el) =>
    el.addEventListener("click", (ev) => {
      if (ev.target.closest("button")) return;
      S.pageId = el.dataset.page;
      S.selectedId = page()?.root?.id || null;
      S.scrollY = 0;
      renderPages(); renderLayers(); renderCanvas(); renderInspector(); renderBreadcrumb();
    }));
  box.querySelectorAll("[data-page-rename]").forEach((el) =>
    el.addEventListener("click", () => renamePage(el.dataset.pageRename)));
  box.querySelectorAll("[data-page-delete]").forEach((el) =>
    el.addEventListener("click", () => deletePage(el.dataset.pageDelete)));
}

async function addPage() {
  if (!S.project) return note("visual: open a project first");
  const name = prompt("Page name:", "About");
  if (!name) return;
  const route = prompt("Route:", `/${name.toLowerCase().replace(/[^a-z0-9]+/g, "-")}`) || "/";
  const fresh = blankPage(name, route);
  if (!S.localMode && S.project.id) {
    await saveNow();
    try {
      const res = unwrap(await post(
        `/api/visual/projects/${encodeURIComponent(S.project.id)}/pages`, { name, route }));
      const created = res?.page || res;
      if (created?.id && created?.root) fresh.id = created.id;
      else if (created?.pages) { setProject(normalizeProject(created)); return; }
    } catch { /* fall through to local add + autosave */ }
  }
  commit((p) => p.pages.push(fresh));
  S.pageId = fresh.id;
  S.selectedId = fresh.root.id;
  renderPages(); renderLayers(); renderCanvas(); renderInspector();
}

async function renamePage(pageId) {
  const target = S.project?.pages.find((p) => p.id === pageId);
  if (!target) return;
  const name = prompt("Page name:", target.name);
  if (!name) return;
  const route = prompt("Route:", target.route) || target.route;
  commit((p) => {
    const pg = p.pages.find((x) => x.id === pageId);
    pg.name = name; pg.route = route;
  });
  if (!S.localMode && S.project.id) {
    try {
      await put(`/api/visual/projects/${encodeURIComponent(S.project.id)}/pages/${encodeURIComponent(pageId)}`,
        S.project.pages.find((p) => p.id === pageId));
    } catch { scheduleSave(); }
  }
}

async function deletePage(pageId) {
  if (!S.project || S.project.pages.length <= 1) return note("visual: a project needs at least one page");
  const target = S.project.pages.find((p) => p.id === pageId);
  if (!confirm(`Delete page "${target?.name}"?`)) return;
  commit((p) => { p.pages = p.pages.filter((x) => x.id !== pageId); });
  if (S.pageId === pageId) {
    S.pageId = S.project.pages[0].id;
    S.selectedId = page()?.root?.id || null;
    renderAll();
  }
  if (!S.localMode && S.project.id) {
    try {
      await vapi(`/api/visual/projects/${encodeURIComponent(S.project.id)}/pages/${encodeURIComponent(pageId)}`,
        { method: "DELETE" });
    } catch { scheduleSave(); }
  }
}

/* ---------------- palette / insertion ---------------- */

function paletteItem(kind, key, label, extra = "") {
  return `<button class="visual-palette-item" draggable="true" data-kind="${kind}" ` +
    `data-key="${escapeHtml(key)}" title="Click to add, or drag onto the canvas">${escapeHtml(label)}${extra}</button>`;
}

function renderPalette() {
  const box = $("visual-palette");
  const byCategory = new Map();
  for (const def of S.catalog) {
    if (!byCategory.has(def.category)) byCategory.set(def.category, []);
    byCategory.get(def.category).push(def);
  }
  let html = "";
  for (const [category, defs] of byCategory) {
    html += `<div class="visual-cat">${escapeHtml(category)}</div><div class="visual-palette-grid">`
      + defs.map((d) => paletteItem("component", d.type, d.label)).join("") + "</div>";
  }
  if (S.blocks.length) {
    html += `<div class="visual-cat">Blocks</div><div class="visual-palette-grid">`
      + S.blocks.map((b) => paletteItem("block", b.id, b.label)).join("") + "</div>";
  }
  const customs = S.project?.components || [];
  if (customs.length) {
    html += `<div class="visual-cat">My components</div><div class="visual-palette-grid">`
      + customs.map((c) => paletteItem("custom", c.id, c.name,
          ` <span data-delete-custom="${escapeHtml(c.id)}" title="Delete component">×</span>`)).join("")
      + "</div>";
  }
  box.innerHTML = html || '<p class="muted">No components available.</p>';
  box.querySelectorAll(".visual-palette-item").forEach((el) => {
    el.addEventListener("click", (ev) => {
      const del = ev.target.closest("[data-delete-custom]");
      if (del) {
        ev.stopPropagation();
        commit((p) => { p.components = p.components.filter((c) => c.id !== del.dataset.deleteCustom); });
        return;
      }
      insertFromPalette(el.dataset.kind, el.dataset.key);
    });
    el.addEventListener("dragstart", (ev) => {
      S.dragPayload = { kind: el.dataset.kind, key: el.dataset.key };
      ev.dataTransfer.setData(DRAG_TYPE, JSON.stringify(S.dragPayload));
      ev.dataTransfer.setData("text/plain", el.dataset.key);
      ev.dataTransfer.effectAllowed = "copy";
    });
  });
}

function nodeFromPalette(kind, key) {
  if (kind === "component") {
    const def = catalogMap().get(key);
    return def ? createNode(def.type, def) : createNode(key);
  }
  if (kind === "block") {
    const block = S.blocks.find((b) => b.id === key);
    return block ? reid(block.root) : null;
  }
  if (kind === "custom") {
    const def = (S.project?.components || []).find((c) => c.id === key);
    if (!def) return null;
    const props = {};
    for (const prop of def.props || []) props[prop.name] = prop.default ?? "";
    return createNode(`custom:${def.id}`, null, { props });
  }
  return null;
}

function insertNode(node, targetId, position) {
  if (!node || !root()) return;
  const target = findNode(root(), targetId) || root();
  if (target.locked && target.id !== root().id) return note("visual: target is locked");
  let next;
  if (position === "inside" || target.id === root().id) {
    next = addNode(root(), target.id, node);
  } else {
    const parent = findParent(root(), target.id) || root();
    const index = parent.children.findIndex((c) => c.id === target.id);
    next = addNode(root(), parent.id, node, position === "before" ? index : index + 1);
  }
  S.selectedId = node.id;
  commitRoot(next);
}

function insertFromPalette(kind, key) {
  if (!S.project) return note("visual: open or create a project first");
  const node = nodeFromPalette(kind, key);
  if (!node) return;
  const target = selected();
  if (target && isContainer(target)) insertNode(node, target.id, "inside");
  else if (target) insertNode(node, target.id, "after");
  else insertNode(node, root().id, "inside");
}

function handleDrop(targetId, position, payload) {
  if (!payload || !root()) return;
  if (payload.kind === "node") {
    if (payload.id === targetId) return;
    const moving = findNode(root(), payload.id);
    if (moving?.locked) return note("visual: node is locked");
    S.selectedId = payload.id;
    commitRoot(moveNode(root(), payload.id, targetId, position));
    return;
  }
  const node = nodeFromPalette(payload.kind, payload.key);
  if (node) insertNode(node, targetId, position);
}

/* ---------------- layers tree ---------------- */

function layerLabel(node) {
  return node.name || catalogMap().get(node.type)?.label || node.type;
}

function renderLayers() {
  const box = $("visual-layers");
  if (!root()) { box.innerHTML = '<p class="muted">No page.</p>'; return; }
  const rows = [];
  const walk = (node, depth) => {
    const hasKids = node.children?.length > 0;
    const collapsed = S.collapsed.has(node.id);
    rows.push(
      `<div class="layer ${node.id === S.selectedId ? "selected" : ""}" draggable="true" ` +
      `data-layer="${escapeHtml(node.id)}" style="padding-left:${4 + depth * 14}px" ` +
      `title="${escapeHtml(node.type)}">` +
      `<button data-layer-toggle="${escapeHtml(node.id)}">${hasKids ? (collapsed ? "▸" : "▾") : "·"}</button>` +
      `<span class="lname" data-layer-name="${escapeHtml(node.id)}">${escapeHtml(layerLabel(node))}</span>` +
      `<span class="ltype">${escapeHtml(node.type.replace("custom:", "◆ "))}</span>` +
      `<button data-layer-eye="${escapeHtml(node.id)}" title="${node.hidden ? "Show" : "Hide"}">${node.hidden ? "○" : "●"}</button>` +
      `<button data-layer-lock="${escapeHtml(node.id)}" title="${node.locked ? "Unlock" : "Lock"}">${node.locked ? "🔒" : "🔓"}</button>` +
      `<button data-layer-dup="${escapeHtml(node.id)}" title="Duplicate">⧉</button>` +
      `<button data-layer-del="${escapeHtml(node.id)}" title="Delete">×</button></div>`);
    if (hasKids && !collapsed) node.children.forEach((c) => walk(c, depth + 1));
  };
  walk(root(), 0);
  box.innerHTML = rows.join("");
  box.querySelectorAll("[data-layer]").forEach((el) => {
    const id = el.dataset.layer;
    el.addEventListener("click", (ev) => {
      if (ev.target.closest("button")) return;
      select(id);
    });
    el.addEventListener("dblclick", (ev) => {
      if (!ev.target.closest("[data-layer-name]")) return;
      const node = findNode(root(), id);
      const name = prompt("Layer name:", node?.name || layerLabel(node));
      if (name) commitRoot(updateNode(root(), id, { name }));
    });
    el.addEventListener("dragstart", (ev) => {
      S.dragPayload = { kind: "node", id };
      ev.dataTransfer.setData(DRAG_TYPE, JSON.stringify(S.dragPayload));
      ev.dataTransfer.effectAllowed = "move";
    });
    el.addEventListener("dragover", (ev) => {
      ev.preventDefault();
      const rect = el.getBoundingClientRect();
      const y = (ev.clientY - rect.top) / rect.height;
      const node = findNode(root(), id);
      const pos = isContainer(node) && y > 0.3 && y < 0.7 ? "inside"
        : y < 0.5 ? "before" : "after";
      el.dataset.dropPos = pos;
      el.classList.remove("drop-before", "drop-after", "drop-inside");
      el.classList.add(`drop-${pos}`);
    });
    el.addEventListener("dragleave", () =>
      el.classList.remove("drop-before", "drop-after", "drop-inside"));
    el.addEventListener("drop", (ev) => {
      ev.preventDefault();
      el.classList.remove("drop-before", "drop-after", "drop-inside");
      let payload = S.dragPayload;
      try {
        const raw = ev.dataTransfer.getData(DRAG_TYPE);
        if (raw) payload = JSON.parse(raw);
      } catch { /* keep module payload */ }
      handleDrop(id, el.dataset.dropPos || "after", payload);
    });
  });
  const bind = (attr, fn) => box.querySelectorAll(`[data-layer-${attr}]`).forEach((el) =>
    el.addEventListener("click", () => fn(el.dataset[`layer${attr[0].toUpperCase()}${attr.slice(1)}`])));
  bind("toggle", (id) => {
    S.collapsed.has(id) ? S.collapsed.delete(id) : S.collapsed.add(id);
    renderLayers();
  });
  bind("eye", (id) => commitRoot(updateNode(root(), id,
    (n) => { n.hidden = !n.hidden; })));
  bind("lock", (id) => commitRoot(updateNode(root(), id,
    (n) => { n.locked = !n.locked; })));
  bind("dup", (id) => duplicateSelected(id));
  bind("del", (id) => deleteSelected(id));
}

function select(id) {
  S.selectedId = id;
  renderLayers(); renderCanvas(); renderInspector(); renderBreadcrumb();
}

function duplicateSelected(id = S.selectedId) {
  if (!id || id === root()?.id) return;
  const { root: next, newId } = duplicateNode(root(), id);
  if (newId) { S.selectedId = newId; commitRoot(next); }
}

function deleteSelected(id = S.selectedId) {
  if (!id || id === root()?.id) return note("visual: the page root cannot be deleted");
  const node = findNode(root(), id);
  if (node?.locked) return note("visual: node is locked");
  const parent = findParent(root(), id);
  S.selectedId = parent?.id || root().id;
  commitRoot(removeNode(root(), id));
}

/* ---------------- canvas / toolbar / breadcrumb ---------------- */

function canvasWidth() {
  if (S.customWidth) return S.customWidth;
  if (S.breakpoint === "tablet") return BREAKPOINTS.tablet;
  if (S.breakpoint === "mobile") return BREAKPOINTS.mobile;
  return null; // desktop: fill available width
}

function layoutCanvas() {
  const frame = $("visual-canvas");
  const scaleBox = $("visual-canvas-scale");
  const wrap = $("visual-canvas-wrap");
  const width = canvasWidth() || Math.max(320, wrap.clientWidth - 40);
  frame.style.width = `${width}px`;
  scaleBox.style.width = `${width * S.zoom}px`;
  scaleBox.style.height = `${frame.offsetHeight * S.zoom}px`;
  scaleBox.style.transform = `scale(${S.zoom})`;
}

function renderCanvas() {
  const has = !!S.project && !!page();
  $("visual-empty").hidden = has;
  $("visual-canvas-scale").hidden = !has;
  if (!has) return;
  $("visual-canvas").srcdoc = renderDocument(page(), S.project.theme, {
    breakpoint: S.breakpoint, preview: S.preview, selectedId: S.selectedId,
    catalog: catalogMap(), customComponents: S.project.components || [],
    scrollY: S.scrollY, locale: S.project.locale || "en",
  });
  layoutCanvas();
}

function renderToolbar() {
  $("visual-undo").disabled = !S.history.canUndo;
  $("visual-redo").disabled = !S.history.canRedo;
  document.querySelectorAll("[data-vbp]").forEach((b) =>
    b.classList.toggle("active", b.dataset.vbp === S.breakpoint && !S.customWidth));
  const width = canvasWidth();
  $("visual-bp-indicator").textContent = S.project
    ? `${S.breakpoint}${width ? ` · ${width}px` : " · full width"} · editing ${
        S.breakpoint === "desktop" ? "base styles" : `${S.breakpoint} overrides`}`
    : "";
  $("visual-preview").classList.toggle("active", S.preview);
  $("visual-preview").textContent = S.preview ? "✎ Edit" : "▶ Preview";
  $("visual-zoom-label").textContent = `${Math.round(S.zoom * 100)}%`;
}

function renderBreadcrumb() {
  const box = $("visual-breadcrumb");
  if (!root() || !S.selectedId) { box.textContent = ""; return; }
  const path = nodePath(root(), S.selectedId);
  box.innerHTML = path.map((n, i) =>
    `${i ? " › " : ""}<button data-crumb="${escapeHtml(n.id)}">${escapeHtml(layerLabel(n))}</button>`,
  ).join("") + (S.preview ? ' <span class="muted">(preview — interactions on, selection off)</span>' : "");
  box.querySelectorAll("[data-crumb]").forEach((el) =>
    el.addEventListener("click", () => select(el.dataset.crumb)));
}

/* ---------------- inspector: properties ---------------- */

function fieldHtml(label, inner) {
  return `<div class="visual-field"><label>${escapeHtml(label)}</label>${inner}</div>`;
}

function propControl(name, schema, value) {
  const kind = schema?.kind || "text";
  const attr = `data-prop="${escapeHtml(name)}"`;
  if (kind === "boolean") {
    return `<input type="checkbox" ${attr} ${value ? "checked" : ""}>`;
  }
  if (kind === "select") {
    const options = schema.options || [];
    return `<select ${attr}>${options.map((o) => {
      const v = typeof o === "object" ? o.value ?? o.label : o;
      const l = typeof o === "object" ? o.label ?? o.value : o;
      return `<option value="${escapeHtml(v)}" ${String(v) === String(value) ? "selected" : ""}>${escapeHtml(l)}</option>`;
    }).join("")}</select>`;
  }
  if (kind === "textarea") {
    return `<textarea ${attr} rows="3">${escapeHtml(value ?? "")}</textarea>`;
  }
  if (kind === "color") {
    const hex = /^#[0-9a-f]{6}$/i.test(value || "") ? value : "#6366f1";
    return `<div class="row"><input type="color" ${attr} value="${hex}">` +
      `<input type="text" ${attr} value="${escapeHtml(value ?? "")}"></div>`;
  }
  if (kind === "number") {
    return `<input type="number" ${attr} value="${escapeHtml(value ?? "")}">`;
  }
  return `<input type="text" ${attr} value="${escapeHtml(value ?? "")}">`;
}

function schemaFor(node) {
  if (node.type.startsWith("custom:")) {
    const def = (S.project.components || [])
      .find((c) => `custom:${c.id}` === node.type);
    const schema = {};
    for (const prop of def?.props || []) {
      schema[prop.name] = { kind: prop.kind || "text", default: prop.default ?? "" };
    }
    return schema;
  }
  const def = catalogMap().get(node.type);
  if (def && Object.keys(def.propSchema).length) return def.propSchema;
  const schema = {};
  for (const [key, value] of Object.entries(node.props || {})) {
    schema[key] = { kind: typeof value === "number" ? "number"
      : typeof value === "boolean" ? "boolean" : "text", default: value };
  }
  return schema;
}

function renderProps(node) {
  const schema = schemaFor(node);
  let html = `<div class="view-head"><span>${escapeHtml(layerLabel(node))}</span>` +
    `<span class="muted">${escapeHtml(node.type)}</span></div>`;
  html += fieldHtml("Name", `<input type="text" data-node-name value="${escapeHtml(node.name || "")}">`);
  html += `<div class="row"><label><input type="checkbox" data-node-hidden ${node.hidden ? "checked" : ""}> Hidden</label>` +
    `<label><input type="checkbox" data-node-locked ${node.locked ? "checked" : ""}> Locked</label></div>`;
  for (const [name, sch] of Object.entries(schema)) {
    const value = node.props?.[name] ?? sch.default ?? "";
    html += fieldHtml(name, propControl(name, sch, value));
  }
  if (!Object.keys(schema).length) {
    html += '<p class="muted">This component has no editable properties.</p>';
  }
  html += `<div class="row wrap"><button data-act="duplicate">Duplicate</button>` +
    `<button data-act="delete">Delete</button>` +
    `<button data-act="save-component">Save as component</button></div>` +
    `<p class="muted">Shortcuts: Ctrl+↑/↓ move · Ctrl+→ indent · Ctrl+← outdent · ` +
    `Ctrl+D duplicate · Del delete</p>`;
  return html;
}

/* ---------------- inspector: styles ---------------- */

const STYLE_GROUPS = [
  ["Layout", [
    ["display", "Display", "select", ["", "block", "flex", "grid", "inline-block", "none"]],
    ["flexDirection", "Direction", "select", ["", "row", "column", "row-reverse", "column-reverse"]],
    ["justifyContent", "Justify", "select", ["", "flex-start", "center", "flex-end", "space-between", "space-around"]],
    ["alignItems", "Align", "select", ["", "stretch", "flex-start", "center", "flex-end", "baseline"]],
    ["flexWrap", "Wrap", "select", ["", "nowrap", "wrap"]],
    ["gap", "Gap", "text"], ["gridTemplateColumns", "Grid columns", "text"],
  ]],
  ["Spacing & size", [
    ["margin", "Margin", "text"], ["padding", "Padding", "text"],
    ["width", "Width", "text"], ["height", "Height", "text"],
    ["maxWidth", "Max width", "text"], ["minHeight", "Min height", "text"],
  ]],
  ["Typography", [
    ["fontSize", "Font size", "text"],
    ["fontWeight", "Weight", "select", ["", "400", "500", "600", "700", "800"]],
    ["textAlign", "Align", "select", ["", "left", "center", "right", "justify"]],
    ["color", "Text color", "color"], ["lineHeight", "Line height", "text"],
    ["fontFamily", "Font family", "text"],
  ]],
  ["Background", [
    ["backgroundColor", "Background color", "color"],
    ["background", "Background (shorthand)", "text"],
  ]],
  ["Border", [
    ["borderWidth", "Border width", "text"],
    ["borderStyle", "Border style", "select", ["", "solid", "dashed", "dotted", "none"]],
    ["borderColor", "Border color", "color"],
    ["borderRadius", "Radius", "text"],
  ]],
  ["Shadow", [
    ["boxShadow", "Box shadow", "text"],
    ["opacity", "Opacity", "text"],
  ]],
];

function colorSwatches() {
  return flattenTokenList(S.project?.theme?.tokens?.colors || {})
    .map(({ path, value }) =>
      `<button class="visual-swatch" data-swatch="$colors.${escapeHtml(path)}" ` +
      `style="background:${escapeHtml(value)}" title="$colors.${escapeHtml(path)} (${escapeHtml(value)})"></button>`)
    .join("");
}

function renderStyles(node) {
  const effective = effectiveStyles(node, S.breakpoint);
  const layer = styleLayer(node, S.breakpoint);
  let html = `<p class="muted">Editing <strong>${S.breakpoint}</strong> ` +
    `${S.breakpoint === "desktop" ? "base styles" : "overrides (cascade over desktop)"}. ` +
    `Color fields accept hex or a theme token like <code>$colors.primary</code>.</p>`;
  for (const [group, fields] of STYLE_GROUPS) {
    html += `<div class="visual-group">${group}</div>`;
    for (const [prop, label, kind, options] of fields) {
      const value = effective[prop] ?? "";
      const overridden = S.breakpoint !== "desktop" && prop in layer;
      const reset = overridden
        ? ` <button data-style-reset="${prop}" title="Remove ${S.breakpoint} override">↺</button>` : "";
      let control;
      if (kind === "select") {
        control = `<select data-style="${prop}">${options.map((o) =>
          `<option value="${o}" ${o === value ? "selected" : ""}>${o || "(default)"}</option>`).join("")}</select>`;
      } else if (kind === "color") {
        const hex = /^#[0-9a-f]{6}$/i.test(value) ? value : "#6366f1";
        control = `<div class="row"><input type="color" data-style="${prop}" value="${hex}">` +
          `<input type="text" data-style="${prop}" value="${escapeHtml(value)}" placeholder="#6366F1 or $colors.primary"></div>` +
          `<div class="visual-swatches" data-swatches-for="${prop}">${colorSwatches()}</div>`;
      } else {
        control = `<input type="text" data-style="${prop}" value="${escapeHtml(value)}">`;
      }
      html += fieldHtml(`${label}${overridden ? " •" : ""}`, control + reset);
    }
    if (group === "Background") {
      const gradient = parseGradient(effective.backgroundImage || "");
      html += `<div class="visual-field"><label>Gradient</label><div class="row">` +
        `<input type="color" data-gradient="from" value="${gradient.from}">` +
        `<input type="color" data-gradient="to" value="${gradient.to}">` +
        `<input type="number" data-gradient="angle" value="${gradient.angle}" title="Angle (deg)" style="width:70px">` +
        `<button data-act="apply-gradient">Apply</button>` +
        `<button data-act="clear-gradient">Clear</button></div></div>`;
    }
    if (group === "Shadow") {
      html += `<div class="row wrap">` +
        [["None", "none"], ["Soft", "0 4px 14px rgba(0,0,0,.18)"],
         ["Card", "$shadows.card"], ["Strong", "0 18px 50px rgba(0,0,0,.45)"]]
          .map(([l, v]) => `<button data-shadow-preset="${escapeHtml(v)}">${l}</button>`).join("") +
        `</div>`;
    }
  }
  return html;
}

function parseGradient(value) {
  const m = String(value).match(
    /linear-gradient\(\s*(\d+)deg\s*,\s*(#[0-9a-f]{6})\s*,\s*(#[0-9a-f]{6})\s*\)/i);
  return m ? { angle: Number(m[1]), from: m[2], to: m[3] }
    : { angle: 135, from: "#6366f1", to: "#06b6d4" };
}

/* ---------------- inspector: bindings ---------------- */

function renderBindings(node) {
  const schema = schemaFor(node);
  const bindings = node.bindings || {};
  let html = `<p class="muted">Bind a property to an API endpoint + JSON path ` +
    `(e.g. endpoint <code>/api/posts</code>, path <code>data.title</code>). ` +
    `Bound values show mock data on the canvas.</p>`;
  for (const name of Object.keys(schema)) {
    const b = bindings[name] || {};
    html += `<div class="visual-group">${escapeHtml(name)}</div>` +
      fieldHtml("Endpoint", `<input type="text" data-binding="${escapeHtml(name)}" data-bfield="endpoint" value="${escapeHtml(b.endpoint || "")}" placeholder="/api/…">`) +
      fieldHtml("JSON path", `<input type="text" data-binding="${escapeHtml(name)}" data-bfield="jsonPath" value="${escapeHtml(b.jsonPath || "")}" placeholder="data.${escapeHtml(name)}">`);
  }
  const list = bindings._list || bindings.list || {};
  html += `<div class="visual-group">List binding (repeat first child)</div>` +
    fieldHtml("Endpoint", `<input type="text" data-binding="_list" data-bfield="endpoint" value="${escapeHtml(list.endpoint || "")}" placeholder="/api/items">`) +
    fieldHtml("JSON path", `<input type="text" data-binding="_list" data-bfield="jsonPath" value="${escapeHtml(list.jsonPath || "")}" placeholder="data">`);
  const submit = node.events?.submit || {};
  html += `<div class="visual-group">Form submit</div>` +
    fieldHtml("Submit endpoint", `<input type="text" data-submit="endpoint" value="${escapeHtml(submit.endpoint || "")}" placeholder="/api/contact">`) +
    fieldHtml("Method", `<select data-submit="method">${["POST", "PUT", "PATCH"].map((m) =>
      `<option ${submit.method === m ? "selected" : ""}>${m}</option>`).join("")}</select>`) +
    `<p class="muted">Applies when this node is a form (or contains the submit button's form).</p>`;
  return html;
}

function renderInspector() {
  const box = $("visual-inspector");
  const activeTab = document.querySelector("[data-vrtab].active")?.dataset.vrtab || "props";
  const node = selected();
  if (!S.project) { box.innerHTML = '<p class="muted">No project open.</p>'; return; }
  if (!node) { box.innerHTML = '<p class="muted">Select a component on the canvas or in Layers.</p>'; return; }
  box.innerHTML = activeTab === "style" ? renderStyles(node)
    : activeTab === "bindings" ? renderBindings(node)
    : renderProps(node);
  wireInspector(box, node);
}

function applyStyle(prop, value) {
  const node = selected();
  if (!node) return;
  const next = updateNode(root(), node.id, (n) => {
    const layer = S.breakpoint === "desktop" ? n.styles : n.responsive[S.breakpoint];
    if (value == null || value === "") delete layer[prop];
    else layer[prop] = value;
  });
  commitRoot(next, { skipInspector: true, coalesce: `style:${node.id}:${prop}`, deferCanvas: true });
}

function wireInspector(box, node) {
  box.querySelectorAll("[data-prop]").forEach((input) => {
    const apply = () => {
      const schema = schemaFor(selected() || node);
      const kind = schema[input.dataset.prop]?.kind;
      let value = input.type === "checkbox" ? input.checked : input.value;
      if (kind === "number") value = value === "" ? "" : Number(value);
      commitRoot(updateNode(root(), node.id, (n) => { n.props[input.dataset.prop] = value; }),
        { skipInspector: true, coalesce: `prop:${node.id}:${input.dataset.prop}`, deferCanvas: true });
      // Keep paired color/text inputs in sync without re-rendering.
      box.querySelectorAll(`[data-prop="${input.dataset.prop}"]`).forEach((other) => {
        if (other !== input && other.type !== "checkbox") other.value = input.value;
      });
    };
    input.addEventListener("input", apply);
    input.addEventListener("change", apply);
  });
  box.querySelector("[data-node-name]")?.addEventListener("input", (ev) =>
    commitRoot(updateNode(root(), node.id, { name: ev.target.value }),
      { skipInspector: true, coalesce: `name:${node.id}` }));
  box.querySelector("[data-node-hidden]")?.addEventListener("change", (ev) =>
    commitRoot(updateNode(root(), node.id, (n) => { n.hidden = ev.target.checked; }),
      { skipInspector: true }));
  box.querySelector("[data-node-locked]")?.addEventListener("change", (ev) =>
    commitRoot(updateNode(root(), node.id, (n) => { n.locked = ev.target.checked; }),
      { skipInspector: true }));

  box.querySelectorAll("[data-style]").forEach((input) => {
    const apply = () => {
      applyStyle(input.dataset.style, input.value);
      box.querySelectorAll(`[data-style="${input.dataset.style}"]`).forEach((other) => {
        if (other !== input && /^#[0-9a-f]{6}$/i.test(input.value)) other.value = input.value;
      });
    };
    input.addEventListener("input", apply);
    input.addEventListener("change", apply);
  });
  box.querySelectorAll("[data-style-reset]").forEach((btn) =>
    btn.addEventListener("click", () => {
      applyStyle(btn.dataset.styleReset, "");
      renderInspector();
    }));
  box.querySelectorAll("[data-swatches-for]").forEach((wrap) =>
    wrap.querySelectorAll("[data-swatch]").forEach((btn) =>
      btn.addEventListener("click", () => {
        applyStyle(wrap.dataset.swatchesFor, btn.dataset.swatch);
        renderInspector();
      })));
  box.querySelectorAll("[data-shadow-preset]").forEach((btn) =>
    btn.addEventListener("click", () => {
      applyStyle("boxShadow", btn.dataset.shadowPreset);
      renderInspector();
    }));

  box.querySelectorAll("[data-binding]").forEach((input) =>
    input.addEventListener("change", () => {
      const prop = input.dataset.binding;
      const field = input.dataset.bfield;
      commitRoot(updateNode(root(), node.id, (n) => {
        n.bindings = n.bindings || {};
        const entry = { ...(n.bindings[prop] || {}), [field]: input.value };
        if (!entry.endpoint && !entry.jsonPath) delete n.bindings[prop];
        else n.bindings[prop] = entry;
      }), { skipInspector: true });
    }));
  box.querySelectorAll("[data-submit]").forEach((input) =>
    input.addEventListener("change", () => {
      commitRoot(updateNode(root(), node.id, (n) => {
        n.events = n.events || {};
        const entry = { method: "POST", ...(n.events.submit || {}),
          [input.dataset.submit]: input.value };
        if (!entry.endpoint) delete n.events.submit;
        else n.events.submit = entry;
      }), { skipInspector: true });
    }));

  box.querySelectorAll("[data-act]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const act = btn.dataset.act;
      if (act === "duplicate") duplicateSelected(node.id);
      else if (act === "delete") deleteSelected(node.id);
      else if (act === "save-component") saveAsComponent(node.id);
      else if (act === "apply-gradient") {
        const get = (k) => box.querySelector(`[data-gradient="${k}"]`).value;
        applyStyle("backgroundImage",
          `linear-gradient(${Number(get("angle")) || 135}deg, ${get("from")}, ${get("to")})`);
        renderInspector();
      } else if (act === "clear-gradient") {
        applyStyle("backgroundImage", "");
        renderInspector();
      }
    }));
}

function saveAsComponent(nodeId) {
  const node = findNode(root(), nodeId);
  if (!node) return;
  const name = prompt("Component name:", node.name || layerLabel(node));
  if (!name) return;
  const propsInput = prompt(
    "Editable props (comma-separated; matching text/props become {{prop}}):", "title,text");
  const propNames = (propsInput || "").split(",").map((s) => s.trim()).filter(Boolean);
  const defRoot = clone(node);
  const props = [];
  for (const propName of propNames) {
    let defaultValue = node.props?.[propName] ?? "";
    let templated = false;
    walkNodes(defRoot, (n) => {
      if (templated) return;
      if (n.props && propName in n.props && typeof n.props[propName] === "string") {
        defaultValue = n.props[propName];
        n.props[propName] = `{{${propName}}}`;
        templated = true;
      }
    });
    props.push({ name: propName, kind: "text", default: defaultValue });
  }
  const component = { id: uid("cmp"), name, props, root: defRoot };
  commit((p) => { p.components = [...(p.components || []), component]; });
  note(`visual: saved component "${name}" — find it under My components`);
}

/* ---------------- theme manager ---------------- */

function renderTheme() {
  const box = $("visual-theme");
  if (!S.project) { box.innerHTML = '<p class="muted">No project open.</p>'; return; }
  const theme = S.project.theme;
  let html = `<div class="view-head"><span>Theme</span></div>`;
  html += fieldHtml("Preset", `<select data-theme-preset>` +
    S.themes.map((t, i) =>
      `<option value="${i}" ${t.name === theme.name && !!t.dark === isDarkTheme(theme) ? "selected" : ""}>` +
      `${escapeHtml(t.name)}${t.dark ? " (dark)" : " (light)"}</option>`).join("") +
    `</select>`);
  html += `<label><input type="checkbox" data-theme-dark ${isDarkTheme(theme) ? "checked" : ""}> Dark variant</label>`;
  for (const group of ["colors", "typography", "spacing", "radius", "shadows"]) {
    const entries = flattenTokenList(theme.tokens?.[group] || {});
    if (!entries.length) continue;
    html += `<div class="visual-group">${group}</div>`;
    for (const { path, value } of entries) {
      const full = `${group}.${path}`;
      if (group === "colors") {
        const hex = /^#[0-9a-f]{6}$/i.test(value) ? value : "#6366f1";
        html += fieldHtml(path, `<div class="row"><input type="color" data-token="${full}" value="${hex}">` +
          `<input type="text" data-token="${full}" value="${escapeHtml(value)}"></div>`);
      } else {
        html += fieldHtml(path, `<input type="text" data-token="${full}" value="${escapeHtml(value)}">`);
      }
    }
  }
  html += `<p class="muted">Tokens are saved with the project and exposed on the ` +
    `canvas as CSS variables (<code>--ss-colors-primary</code> …). Reference them ` +
    `in styles as <code>$colors.primary</code>.</p>`;
  box.innerHTML = html;

  box.querySelector("[data-theme-preset]")?.addEventListener("change", (ev) => {
    const preset = S.themes[Number(ev.target.value)];
    if (!preset) return;
    commit((p) => {
      p.theme = { name: preset.name, tokens: clone(preset.tokens),
        dark: { colors: clone(preset.darkColors || {}), enabled: !!preset.dark } };
    });
  });
  box.querySelector("[data-theme-dark]")?.addEventListener("change", (ev) => {
    const dark = ev.target.checked;
    const match = S.themes.find((t) => t.name === theme.name && !!t.dark === dark);
    commit((p) => {
      if (match) p.theme = { name: match.name, tokens: clone(match.tokens),
        dark: { colors: clone(match.darkColors || {}), enabled: dark } };
      else p.theme.dark = { ...(typeof p.theme.dark === "object" ? p.theme.dark : {}),
        colors: p.theme.dark?.colors || {}, enabled: dark };
    });
  });
  box.querySelectorAll("[data-token]").forEach((input) =>
    input.addEventListener("input", () => {
      commit((p) => { p.theme.tokens = setToken(p.theme.tokens, input.dataset.token, input.value); },
        { skipTheme: true, skipInspector: true, coalesce: `token:${input.dataset.token}`, deferCanvas: true });
      box.querySelectorAll(`[data-token="${input.dataset.token}"]`).forEach((other) => {
        if (other !== input && /^#[0-9a-f]{6}$/i.test(input.value)) other.value = input.value;
      });
    }));
}

/* ---------------- code generation / export / import ---------------- */

function renderCode() {
  const box = $("visual-code");
  box.innerHTML =
    `<div class="view-head"><span>Generate code</span></div>` +
    fieldHtml("Target", `<select id="visual-gen-target">` +
      ["html", "react", "next", "vue", "nuxt", "angular", "svelte"]
        .map((t) => `<option>${t}</option>`).join("") + `</select>`) +
    fieldHtml("Styling", `<select id="visual-gen-styling">` +
      ["css", "tailwind", "bootstrap"].map((t) => `<option>${t}</option>`).join("") + `</select>`) +
    `<label><input type="checkbox" id="visual-gen-force"> Force (overwrite conflicts)</label>` +
    `<div class="row wrap"><button id="visual-generate">Generate</button>` +
    `<button id="visual-export">Export zip</button></div>` +
    `<div id="visual-gen-report" class="visual-report">` +
    (S.localMode || !S.project?.id
      ? '<p class="muted">Code generation and export need a server-saved project.</p>'
      : '<p class="muted">Generate writes project files via the visual API and reports conflicts/unsupported nodes.</p>') +
    `</div>`;
  $("visual-generate").addEventListener("click", generateCode);
  $("visual-export").addEventListener("click", exportZip);
}

function normalizeReport(payload) {
  const data = unwrap(payload) || {};
  const report = data.report && typeof data.report === "object" ? data.report : data;
  let files = report.files || report.written || [];
  if (files && !Array.isArray(files) && typeof files === "object") {
    files = Object.entries(files).map(([path, content]) => ({ path, content }));
  }
  files = (Array.isArray(files) ? files : []).map((f) =>
    typeof f === "string" ? { path: f } : { path: f.path || f.name || "file", content: f.content });
  const list = (v) => (Array.isArray(v) ? v : v ? [v] : []);
  return {
    files,
    conflicts: list(report.conflicts),
    unsupported: list(report.unsupported),
    warnings: list(report.warnings),
    message: report.message || data.message || "",
  };
}

async function generateCode() {
  const reportBox = $("visual-gen-report");
  if (!S.project?.id || S.localMode) {
    reportBox.innerHTML = '<p class="sev-warning">Save the project to the server first (local mode cannot generate).</p>';
    return;
  }
  await saveNow();
  reportBox.innerHTML = '<p class="muted">Generating…</p>';
  try {
    const payload = await post(
      `/api/visual/projects/${encodeURIComponent(S.project.id)}/generate`, {
        target: $("visual-gen-target").value,
        styling: $("visual-gen-styling").value,
        force: $("visual-gen-force").checked,
      });
    const report = normalizeReport(payload);
    S.codeFiles = report.files;
    const describe = (item) => escapeHtml(
      typeof item === "string" ? item : item.path || item.message || JSON.stringify(item));
    reportBox.innerHTML =
      (report.message ? `<p>${escapeHtml(report.message)}</p>` : "") +
      `<p><strong>${report.files.length}</strong> file(s)` +
      (report.conflicts.length ? ` · <span class="sev-warning">${report.conflicts.length} conflict(s)</span>` : "") +
      (report.unsupported.length ? ` · <span class="sev-warning">${report.unsupported.length} unsupported</span>` : "") +
      `</p>` +
      report.files.map((f, i) =>
        `<div class="visual-file" data-code-file="${i}">${escapeHtml(f.path)}</div>`).join("") +
      (report.conflicts.length
        ? `<div class="visual-group">Conflicts</div>` + report.conflicts.map((c) => `<div class="sev-warning">${describe(c)}</div>`).join("") : "") +
      (report.unsupported.length
        ? `<div class="visual-group">Unsupported</div>` + report.unsupported.map((c) => `<div class="sev-warning">${describe(c)}</div>`).join("") : "") +
      (report.warnings.length
        ? `<div class="visual-group">Warnings</div>` + report.warnings.map((c) => `<div>${describe(c)}</div>`).join("") : "") +
      `<pre id="visual-code-preview" hidden></pre>`;
    reportBox.querySelectorAll("[data-code-file]").forEach((el) =>
      el.addEventListener("click", () => {
        reportBox.querySelectorAll(".visual-file").forEach((f) =>
          f.classList.toggle("selected", f === el));
        const file = S.codeFiles[Number(el.dataset.codeFile)];
        const preview = $("visual-code-preview");
        preview.hidden = false;
        preview.textContent = file.content != null ? String(file.content)
          : "(file content was not returned by the API — it was written to the workspace)";
      }));
  } catch (err) {
    reportBox.innerHTML = `<p class="sev-error">Generate failed: ${escapeHtml(err.message)}</p>`;
  }
}

async function exportZip() {
  if (!S.project?.id || S.localMode) return note("visual: export needs a server-saved project");
  await saveNow();
  try {
    const res = await fetch(
      `/api/visual/projects/${encodeURIComponent(S.project.id)}/export`,
      { headers: { "X-Studio-Token": token } });
    if (!res.ok) throw new Error(`HTTP ${res.status}`);
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${S.project.name.replace(/[^\w-]+/g, "-") || "spanstack-visual"}.zip`;
    a.click();
    URL.revokeObjectURL(url);
  } catch (err) {
    note(`visual: export failed (${err.message})`);
  }
}

async function importFile(file) {
  let parsed;
  try {
    parsed = JSON.parse(await file.text());
  } catch {
    return note("visual: import file is not valid JSON");
  }
  const candidate = parsed?.pages ? parsed : parsed?.project || parsed?.data || parsed;
  if (!S.localMode) {
    try {
      const imported = normalizeProject(await post("/api/visual/import", candidate));
      if (imported?.id) {
        await refreshProjects();
        setProject(imported);
        note(`visual: imported ${imported.name}`);
        return;
      }
      await refreshProjects();
      if (S.projects.length) { await openProject(S.projects[0].id); return; }
      throw new Error("import returned no project");
    } catch (err) {
      note(`visual: server import failed (${err.message}) — opening locally`);
    }
  }
  const local = normalizeProject(candidate);
  if (local) setProject({ ...local, id: null }, { local: true });
  else note("visual: could not understand that project JSON");
}

/* ---------------- assets ---------------- */

function assetUrl(asset) {
  return asset?.url || asset?.path || asset?.src || "";
}

function renderAssets() {
  const box = $("visual-assets");
  if (!box) return;
  if (S.localMode || !S.project?.id) {
    box.innerHTML = '<p class="muted">Assets need a server-saved project.</p>';
    return;
  }
  const assets = S.assets.length ? S.assets : (S.project.assets || []);
  box.innerHTML = assets.length
    ? assets.map((a, i) => assetUrl(a)
        ? `<img src="${escapeHtml(assetUrl(a))}" alt="${escapeHtml(a.name || "asset")}" data-asset="${i}" title="Click to insert as image">`
        : `<div class="item">${escapeHtml(a.name || "asset")}</div>`).join("")
    : '<p class="muted">No assets uploaded.</p>';
  box.querySelectorAll("[data-asset]").forEach((el) =>
    el.addEventListener("click", () => {
      const asset = assets[Number(el.dataset.asset)];
      const def = catalogMap().get("image");
      const node = createNode("image", def,
        { props: { src: assetUrl(asset), alt: asset.name || "Image" } });
      const target = selected();
      insertNode(node, target && isContainer(target) ? target.id : root().id,
        target && isContainer(target) ? "inside" : "inside");
    }));
}

async function loadAssets() {
  if (S.localMode || !S.project?.id) return;
  try {
    const data = unwrap(await vapi("/api/visual/assets"));
    S.assets = Array.isArray(data) ? data : data?.assets || [];
    renderAssets();
  } catch { /* assets are optional */ }
}

async function uploadAsset(file) {
  if (!S.project?.id || S.localMode) return note("visual: assets need a server-saved project");
  const dataUrl = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = reject;
    reader.readAsDataURL(file);
  });
  try {
    const created = unwrap(await post("/api/visual/assets", {
      name: file.name, contentType: file.type,
      data: String(dataUrl).split(",")[1] || "",
      projectId: S.project.id,
    }));
    const asset = created?.asset || created;
    if (asset && assetUrl(asset)) {
      S.assets = [...S.assets, asset];
      commit((p) => { p.assets = [...(p.assets || []), asset]; }, { skipInspector: true });
      renderAssets();
    } else {
      await loadAssets();
    }
    note(`visual: uploaded ${file.name}`);
  } catch (err) {
    note(`visual: asset upload failed (${err.message})`);
  }
}

/* ---------------- version history ---------------- */

async function renderHistory() {
  const box = $("visual-history");
  if (!S.project) { box.innerHTML = '<p class="muted">No project open.</p>'; return; }
  if (S.localMode || !S.project.id) {
    box.innerHTML = '<p class="muted">Version history needs a server-saved project. ' +
      'Undo/redo (Ctrl+Z / Ctrl+Y) works locally.</p>';
    return;
  }
  box.innerHTML = `<div class="row"><button id="visual-history-save">Save named version</button>` +
    `<button id="visual-history-refresh">↻</button></div><div id="visual-history-list" class="muted">Loading…</div>`;
  $("visual-history-refresh").addEventListener("click", renderHistory);
  $("visual-history-save").addEventListener("click", async () => {
    const name = prompt("Version name:", `Version ${new Date().toLocaleString()}`);
    if (!name) return;
    await saveNow();
    try {
      await post(`/api/visual/projects/${encodeURIComponent(S.project.id)}/history`, { name });
      renderHistory();
    } catch (err) { note(`visual: save version failed (${err.message})`); }
  });
  try {
    const data = unwrap(await vapi(
      `/api/visual/projects/${encodeURIComponent(S.project.id)}/history`));
    const versions = Array.isArray(data) ? data
      : data?.versions || data?.history || data?.items || [];
    const list = $("visual-history-list");
    if (!list) return;
    list.innerHTML = versions.length ? versions.map((v) => {
      const version = v.version ?? v.id;
      const label = v.name || v.label || `Version ${version}`;
      const when = v.createdAt || v.created_at || v.savedAt || "";
      return `<div class="item">${escapeHtml(label)} ` +
        `<span class="muted">${escapeHtml(String(when).slice(0, 16).replace("T", " "))}</span>` +
        `<span class="actions"><button data-restore="${escapeHtml(version)}">Restore</button></span></div>`;
    }).join("") : "No saved versions yet.";
    list.querySelectorAll("[data-restore]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        if (!confirm("Restore this version? Current state is autosaved first.")) return;
        await saveNow();
        try {
          const restored = normalizeProject(await post(
            `/api/visual/projects/${encodeURIComponent(S.project.id)}/history/${encodeURIComponent(btn.dataset.restore)}/restore`, {}));
          if (restored?.pages?.length) setProject({ ...restored, id: restored.id || S.project.id });
          else await openProject(S.project.id);
          note("visual: version restored");
        } catch (err) { note(`visual: restore failed (${err.message})`); }
      }));
  } catch (err) {
    const list = $("visual-history-list");
    if (list) list.textContent = `History unavailable: ${err.message}`;
  }
}

/* ---------------- undo/redo + keyboard ---------------- */

function undo() {
  const state = S.history.undo();
  if (!state) return;
  S.project = state;
  if (!page()) S.pageId = S.project.pages[0]?.id;
  if (!selected()) S.selectedId = root()?.id;
  renderAfterCommit();
  scheduleSave();
}
function redo() {
  const state = S.history.redo();
  if (!state) return;
  S.project = state;
  if (!page()) S.pageId = S.project.pages[0]?.id;
  if (!selected()) S.selectedId = root()?.id;
  renderAfterCommit();
  scheduleSave();
}

function onKeydown(ev) {
  if ($("visual-area").hidden || !S.project) return;
  const target = ev.target;
  const typing = target && (target.tagName === "INPUT" || target.tagName === "TEXTAREA"
    || target.tagName === "SELECT" || target.isContentEditable);
  const mod = ev.ctrlKey || ev.metaKey;
  if (mod && ev.key.toLowerCase() === "s") {
    ev.preventDefault(); ev.stopPropagation(); saveNow(); return;
  }
  if (typing) return;
  const key = ev.key.toLowerCase();
  const handled = () => { ev.preventDefault(); ev.stopPropagation(); };
  if (mod && key === "z" && !ev.shiftKey) { handled(); undo(); }
  else if ((mod && key === "y") || (mod && key === "z" && ev.shiftKey)) { handled(); redo(); }
  else if (mod && key === "d") { handled(); duplicateSelected(); }
  else if (mod && ev.key === "ArrowUp") { handled(); commitRoot(moveSibling(root(), S.selectedId, -1)); }
  else if (mod && ev.key === "ArrowDown") { handled(); commitRoot(moveSibling(root(), S.selectedId, 1)); }
  else if (mod && ev.key === "ArrowRight") { handled(); commitRoot(indentNode(root(), S.selectedId)); }
  else if (mod && ev.key === "ArrowLeft") { handled(); commitRoot(outdentNode(root(), S.selectedId)); }
  else if ((ev.key === "Delete" || ev.key === "Backspace") && !mod) { handled(); deleteSelected(); }
}

/* ---------------- wiring / entry ---------------- */

export function initVisual(deps) {
  api = deps.api;
  note = deps.note || note;
  token = deps.token || "";
  if (started) { if (S.loaded) refreshProjects(); return; }
  started = true;

  $("visual-new-blank").addEventListener("click", () => createProject("blank"));
  $("visual-new-landing").addEventListener("click", () => createProject("landing"));
  $("visual-rename-project").addEventListener("click", () => {
    if (!S.project) return;
    const name = prompt("Project name:", S.project.name);
    if (name) commit((p) => { p.name = name; });
  });
  $("visual-delete-project").addEventListener("click", async () => {
    if (!S.project) return;
    if (!confirm(`Delete project "${S.project.name}"?`)) return;
    const id = S.project.id;
    setProject(null);
    S.project = null;
    renderAll();
    if (id && !S.localMode) {
      try {
        await vapi(`/api/visual/projects/${encodeURIComponent(id)}`, { method: "DELETE" });
      } catch (err) { note(`visual: delete failed (${err.message})`); }
      await refreshProjects();
    }
  });
  $("visual-add-page").addEventListener("click", addPage);
  $("visual-import-file").addEventListener("change", (ev) => {
    if (ev.target.files[0]) importFile(ev.target.files[0]);
    ev.target.value = "";
  });
  $("visual-asset-file").addEventListener("change", (ev) => {
    if (ev.target.files[0]) uploadAsset(ev.target.files[0]);
    ev.target.value = "";
  });

  document.querySelectorAll("[data-vtab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-vtab]").forEach((b) =>
        b.classList.toggle("active", b === btn));
      document.querySelectorAll(".visual-tab").forEach((t) =>
        t.classList.toggle("active", t.id === `visual-tab-${btn.dataset.vtab}`));
      if (btn.dataset.vtab === "history") renderHistory();
      if (btn.dataset.vtab === "theme") renderTheme();
      if (btn.dataset.vtab === "code") renderCode();
      if (btn.dataset.vtab === "design") loadAssets();
    }));
  document.querySelectorAll("[data-vrtab]").forEach((btn) =>
    btn.addEventListener("click", () => {
      document.querySelectorAll("[data-vrtab]").forEach((b) =>
        b.classList.toggle("active", b === btn));
      renderInspector();
    }));

  $("visual-undo").addEventListener("click", undo);
  $("visual-redo").addEventListener("click", redo);
  document.querySelectorAll("[data-vbp]").forEach((btn) =>
    btn.addEventListener("click", () => {
      S.breakpoint = btn.dataset.vbp;
      S.customWidth = null;
      $("visual-custom-width").value = "";
      renderToolbar(); renderCanvas(); renderInspector();
    }));
  $("visual-custom-width").addEventListener("change", (ev) => {
    const width = Number(ev.target.value);
    if (!width) { S.customWidth = null; }
    else {
      S.customWidth = Math.max(240, Math.min(2560, width));
      S.breakpoint = S.customWidth <= 480 ? "mobile"
        : S.customWidth <= 900 ? "tablet" : "desktop";
    }
    renderToolbar(); renderCanvas(); renderInspector();
  });
  $("visual-zoom").addEventListener("input", (ev) => {
    S.zoom = Number(ev.target.value) / 100;
    renderToolbar(); layoutCanvas();
  });
  $("visual-preview").addEventListener("click", () => {
    S.preview = !S.preview;
    renderToolbar(); renderCanvas(); renderBreadcrumb();
  });

  window.addEventListener("resize", () => {
    if (!$("visual-area").hidden) layoutCanvas();
  });
  window.addEventListener("message", (ev) => {
    const frame = $("visual-canvas");
    if (ev.source !== frame.contentWindow) return;
    const msg = ev.data || {};
    if (msg.source !== "spanstack-visual") return;
    if (msg.type === "select" && !S.preview) {
      select(String(msg.id).split("::")[0]);
    } else if (msg.type === "hover" && !S.preview) {
      const id = String(msg.id).split("::")[0];
      const node = root() && findNode(root(), id);
      if (node) $("visual-breadcrumb").title =
        nodePath(root(), id).map(layerLabel).join(" › ");
    } else if (msg.type === "drop") {
      let payload = S.dragPayload;
      try { if (msg.data) payload = JSON.parse(msg.data); } catch { /* keep */ }
      handleDrop(String(msg.id).split("::")[0], msg.position || "inside", payload);
      S.dragPayload = null;
    } else if (msg.type === "scroll") {
      S.scrollY = msg.y || 0;
    } else if (msg.type === "submit") {
      note(`visual preview: form submit${msg.endpoint ? ` → ${msg.endpoint}` : " (no endpoint bound)"}`);
    }
  });
  document.addEventListener("keydown", onKeydown, true);

  renderAll();
  loadAll().then(loadAssets);
}
