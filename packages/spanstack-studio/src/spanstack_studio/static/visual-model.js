// Spanstack Studio — Visual Development pure model helpers (no DOM).
// Unit-tested with node --test (packages/spanstack-frontend/js/tests/visual-model.test.js).
// Project schema v1: {id,name,theme:{name,tokens:{colors,typography,spacing,
// radius,shadows},dark},pages:[{id,name,route,root:Node}],components:[],assets:[]}
// Node: {id,type,name?,props,styles,responsive:{tablet,mobile},children,
//        bindings,events,hidden,locked}

export const BREAKPOINTS = { desktop: null, tablet: 768, mobile: 390 };
export const BREAKPOINT_ORDER = ["desktop", "tablet", "mobile"];

let counter = 0;
export function uid(prefix = "n") {
  counter += 1;
  const rand = Math.random().toString(36).slice(2, 8);
  return `${prefix}_${Date.now().toString(36)}${counter.toString(36)}${rand}`;
}

export function clone(value) {
  if (value == null) return value;
  return typeof structuredClone === "function"
    ? structuredClone(value)
    : JSON.parse(JSON.stringify(value));
}

/* ---------------- escaping / URL + style safety ---------------- */

export function escapeHtml(text) {
  return String(text ?? "")
    .replaceAll("&", "&amp;").replaceAll("<", "&lt;").replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;").replaceAll("'", "&#39;");
}
export const escapeAttr = escapeHtml;

/** Allow http(s)/mailto/tel, fragments, relative paths, data:image. Else "#". */
export function safeUrl(url) {
  const raw = String(url ?? "").trim();
  if (!raw) return "#";
  if (/^(https?:|mailto:|tel:)/i.test(raw)) return raw;
  if (/^data:image\/(png|jpe?g|gif|webp|svg\+xml);/i.test(raw)) return raw;
  if (/^[#/?]/.test(raw) || /^[\w.-]+(\/[\w./-]*)?([?#].*)?$/.test(raw)) return raw;
  return "#";
}

const SAFE_STYLE_VALUE = /^[^;{}<>\\]*$/;
export function sanitizeStyleValue(value) {
  const v = String(value ?? "").trim();
  if (!v || !SAFE_STYLE_VALUE.test(v)) return "";
  if (/expression\s*\(|javascript:|vbscript:|-moz-binding/i.test(v)) return "";
  // url(...) only with a safe scheme.
  const urlMatch = v.match(/url\(\s*['"]?([^'")]+)['"]?\s*\)/i);
  if (urlMatch && safeUrl(urlMatch[1]) === "#" && !urlMatch[1].startsWith("#")) return "";
  return v;
}

export function kebab(prop) {
  return String(prop).replace(/[A-Z]/g, (c) => `-${c.toLowerCase()}`);
}

/** Token reference "$colors.primary" -> var(--ss-colors-primary). */
export function resolveTokenRef(value) {
  const v = String(value ?? "").trim();
  const m = v.match(/^\$([\w-]+(?:\.[\w-]+)+)$/);
  if (m) return `var(--ss-${m[1].split(".").join("-")})`;
  return v;
}

/** Style object (camelCase or kebab keys) -> inline CSS text, sanitized. */
export function stylesToCss(styles) {
  const parts = [];
  for (const [prop, raw] of Object.entries(styles || {})) {
    if (raw == null || raw === "") continue;
    if (!/^[a-zA-Z-]+$/.test(prop)) continue;
    const value = sanitizeStyleValue(resolveTokenRef(raw));
    if (value) parts.push(`${kebab(prop)}:${value}`);
  }
  return parts.join(";");
}

/* ---------------- theme tokens ---------------- */

function flattenTokens(group, prefix, out) {
  for (const [key, value] of Object.entries(group || {})) {
    const name = `${prefix}-${key}`;
    if (value && typeof value === "object") flattenTokens(value, name, out);
    else {
      const v = sanitizeStyleValue(value);
      if (v) out[`--ss-${name}`] = v;
    }
  }
}

/** theme.tokens -> {"--ss-colors-primary": "#6366F1", ...} */
export function tokensToCssVars(theme) {
  const out = {};
  for (const [group, values] of Object.entries(theme?.tokens || {})) {
    if (values && typeof values === "object") flattenTokens(values, group, out);
  }
  return out;
}

export function tokensToCssText(theme) {
  return Object.entries(tokensToCssVars(theme))
    .map(([k, v]) => `${k}:${v}`).join(";");
}

/** Flat [{path:"colors.primary", value}] list for token editors/swatches. */
export function flattenTokenList(tokens, prefix = "", out = []) {
  for (const [key, value] of Object.entries(tokens || {})) {
    const path = prefix ? `${prefix}.${key}` : key;
    if (value && typeof value === "object") flattenTokenList(value, path, out);
    else out.push({ path, value });
  }
  return out;
}

export function setToken(tokens, path, value) {
  const next = clone(tokens || {});
  const parts = path.split(".");
  let cursor = next;
  for (const part of parts.slice(0, -1)) cursor = cursor[part] ??= {};
  cursor[parts[parts.length - 1]] = value;
  return next;
}

/* ---------------- nodes: create / find / path ---------------- */

export function normalizeNode(node) {
  const n = node && typeof node === "object" ? node : {};
  return {
    id: n.id || uid("n"),
    type: n.type || "container",
    ...(n.name ? { name: n.name } : {}),
    props: { ...(n.props || {}) },
    styles: { ...(n.styles || {}) },
    responsive: {
      tablet: { ...(n.responsive?.tablet || {}) },
      mobile: { ...(n.responsive?.mobile || {}) },
    },
    children: (n.children || []).map(normalizeNode),
    bindings: clone(n.bindings || {}),
    events: clone(n.events || {}),
    hidden: !!n.hidden,
    locked: !!n.locked,
  };
}

/** Defaults from a component definition's propSchema + defaultProps. */
export function propDefaults(def) {
  const props = {};
  for (const [name, schema] of Object.entries(def?.propSchema || {})) {
    if (schema && "default" in schema) props[name] = clone(schema.default);
  }
  return { ...props, ...clone(def?.defaultProps || {}) };
}

export function createNode(type, def = null, overrides = {}) {
  return normalizeNode({
    id: uid("n"),
    type,
    name: def?.label || undefined,
    props: { ...propDefaults(def), ...(overrides.props || {}) },
    styles: { ...clone(def?.defaultStyles || {}), ...(overrides.styles || {}) },
    children: overrides.children || [],
    bindings: overrides.bindings || {},
    events: overrides.events || {},
  });
}

/** Deep-copy a subtree with fresh ids (blocks, duplicate, custom insert). */
export function reid(node) {
  const copy = normalizeNode(clone(node));
  const walk = (n) => { n.id = uid("n"); n.children.forEach(walk); };
  walk(copy);
  return copy;
}

export function findNode(root, id) {
  if (!root || !id) return null;
  if (root.id === id) return root;
  for (const child of root.children || []) {
    const hit = findNode(child, id);
    if (hit) return hit;
  }
  return null;
}

export function findParent(root, id) {
  if (!root) return null;
  for (const child of root.children || []) {
    if (child.id === id) return root;
    const hit = findParent(child, id);
    if (hit) return hit;
  }
  return null;
}

/** [root, ..., node] or [] when absent. */
export function nodePath(root, id) {
  if (!root) return [];
  if (root.id === id) return [root];
  for (const child of root.children || []) {
    const rest = nodePath(child, id);
    if (rest.length) return [root, ...rest];
  }
  return [];
}

export function isDescendant(root, ancestorId, id) {
  const ancestor = findNode(root, ancestorId);
  return !!ancestor && ancestorId !== id && !!findNode(ancestor, id);
}

export function walkNodes(root, fn, depth = 0) {
  if (!root) return;
  fn(root, depth);
  for (const child of root.children || []) walkNodes(child, fn, depth + 1);
}

/* ---------------- immutable-ish tree ops (return new root) ---------------- */

export function addNode(root, parentId, node, index = null) {
  const next = clone(root);
  const parent = findNode(next, parentId) || next;
  const at = index == null ? parent.children.length
    : Math.max(0, Math.min(index, parent.children.length));
  parent.children.splice(at, 0, normalizeNode(node));
  return next;
}

/** patch: object merged shallowly, or fn(node) mutating the cloned node. */
export function updateNode(root, id, patch) {
  const next = clone(root);
  const node = findNode(next, id);
  if (!node) return root;
  if (typeof patch === "function") patch(node);
  else Object.assign(node, clone(patch));
  return next;
}

export function removeNode(root, id) {
  if (!root || root.id === id) return root; // root is never removable
  const next = clone(root);
  const parent = findParent(next, id);
  if (parent) parent.children = parent.children.filter((c) => c.id !== id);
  return next;
}

/** Returns {root, newId} — copy inserted right after the original. */
export function duplicateNode(root, id) {
  const original = findNode(root, id);
  if (!original || root.id === id) return { root, newId: null };
  const copy = reid(original);
  const parent = findParent(root, id);
  const index = parent.children.findIndex((c) => c.id === id);
  return { root: addNode(root, parent.id, copy, index + 1), newId: copy.id };
}

/**
 * Move node relative to target: position "before" | "after" | "inside".
 * Refuses cycles and moving the root. Returns new root (or original if no-op).
 */
export function moveNode(root, id, targetId, position = "after") {
  if (!root || id === targetId || root.id === id) return root;
  if (isDescendant(root, id, targetId)) return root;
  const moving = findNode(root, id);
  const target = findNode(root, targetId);
  if (!moving || !target) return root;
  if (position === "inside") {
    return addNode(removeNode(root, id), targetId, moving);
  }
  const without = removeNode(root, id);
  const parent = findParent(without, targetId) || without;
  const index = parent.children.findIndex((c) => c.id === targetId);
  if (index === -1) return root;
  return addNode(without, parent.id, moving, position === "before" ? index : index + 1);
}

/** Ctrl+ArrowUp/Down: swap with previous/next sibling. */
export function moveSibling(root, id, direction) {
  const parent = findParent(root, id);
  if (!parent) return root;
  const index = parent.children.findIndex((c) => c.id === id);
  const swap = index + direction;
  if (swap < 0 || swap >= parent.children.length) return root;
  const next = clone(root);
  const p = findNode(next, parent.id);
  [p.children[index], p.children[swap]] = [p.children[swap], p.children[index]];
  return next;
}

/** Indent: become last child of previous sibling. Outdent: after parent. */
export function indentNode(root, id) {
  const parent = findParent(root, id);
  if (!parent) return root;
  const index = parent.children.findIndex((c) => c.id === id);
  if (index <= 0) return root;
  return moveNode(root, id, parent.children[index - 1].id, "inside");
}

export function outdentNode(root, id) {
  const parent = findParent(root, id);
  if (!parent || parent.id === root.id) return root;
  return moveNode(root, id, parent.id, "after");
}

/* ---------------- breakpoint styles ---------------- */

/** Cascaded effective styles: desktop <- tablet <- mobile. */
export function effectiveStyles(node, breakpoint = "desktop") {
  const base = { ...(node?.styles || {}) };
  if (breakpoint === "tablet" || breakpoint === "mobile") {
    Object.assign(base, node?.responsive?.tablet || {});
  }
  if (breakpoint === "mobile") Object.assign(base, node?.responsive?.mobile || {});
  return base;
}

/** The style layer an edit at this breakpoint writes to. */
export function styleLayer(node, breakpoint) {
  if (breakpoint === "tablet") return node.responsive?.tablet || {};
  if (breakpoint === "mobile") return node.responsive?.mobile || {};
  return node.styles || {};
}

/** New node with prop set (value ""/null deletes) at the breakpoint layer. */
export function withStyle(node, breakpoint, prop, value) {
  const next = normalizeNode(clone(node));
  const layer = breakpoint === "desktop" ? next.styles : next.responsive[breakpoint];
  if (value == null || value === "") delete layer[prop];
  else layer[prop] = value;
  return next;
}

/* ---------------- undo/redo history (JSON snapshots) ---------------- */

export class History {
  constructor(limit = 50) {
    this.limit = limit;
    this.stack = [];
    this.index = -1;
  }
  reset(state) { this.stack = [JSON.stringify(state)]; this.index = 0; }
  push(state) {
    const snap = JSON.stringify(state);
    if (snap === this.stack[this.index]) return false;
    this.stack = this.stack.slice(0, this.index + 1);
    this.stack.push(snap);
    if (this.stack.length > this.limit) this.stack.shift();
    this.index = this.stack.length - 1;
    return true;
  }
  /** Replace current snapshot (coalescing rapid edits like typing). */
  replace(state) {
    if (this.index < 0) return this.push(state);
    this.stack[this.index] = JSON.stringify(state);
    this.stack = this.stack.slice(0, this.index + 1);
    return true;
  }
  get canUndo() { return this.index > 0; }
  get canRedo() { return this.index < this.stack.length - 1; }
  undo() { return this.canUndo ? JSON.parse(this.stack[--this.index]) : null; }
  redo() { return this.canRedo ? JSON.parse(this.stack[++this.index]) : null; }
  current() { return this.index >= 0 ? JSON.parse(this.stack[this.index]) : null; }
}

/* ---------------- API envelope normalization (defensive) ---------------- */

/** Accept {data:{...}}, {data:[...]}, bare objects/arrays. */
export function unwrap(payload) {
  if (payload && typeof payload === "object" && "data" in payload
      && payload.data && typeof payload.data === "object") {
    return payload.data;
  }
  return payload;
}

export function normalizeCatalog(payload) {
  const data = unwrap(payload) || {};
  const list = (v) => (Array.isArray(v) ? v : []);
  return {
    components: list(data.components).filter((c) => c && c.type).map((c) => ({
      type: c.type,
      label: c.label || c.type,
      category: c.category || "General",
      propSchema: c.propSchema || c.props || {},
      defaultProps: c.defaultProps || {},
      defaultStyles: c.defaultStyles || {},
      container: !!c.container,
    })),
    blocks: list(data.blocks).filter((b) => b && b.root)
      .map((b) => ({ id: b.id || uid("block"), label: b.label || b.id || "Block", root: b.root })),
    themes: list(data.themes).filter((t) => t && (t.name || t.tokens))
      .map((t) => ({ name: t.name || "Theme", tokens: t.tokens || {},
        dark: t.dark?.enabled ?? (t.dark === true || /dark/i.test(t.name || "")),
        darkColors: (t.dark && typeof t.dark === "object" && t.dark.colors) || {} })),
  };
}

export function normalizeProjectList(payload) {
  const data = unwrap(payload);
  const list = Array.isArray(data) ? data
    : data?.projects || data?.items || [];
  return (Array.isArray(list) ? list : [])
    .filter((p) => p && (p.id || p.name))
    .map((p) => ({ id: p.id, name: p.name || "Untitled", updatedAt: p.updatedAt || p.updated_at || null }));
}

export function normalizeProject(payload) {
  const data = unwrap(payload);
  const p = data?.project && typeof data.project === "object" ? data.project : data;
  if (!p || typeof p !== "object") return null;
  const pages = (Array.isArray(p.pages) && p.pages.length ? p.pages : [blankPage()])
    .map((page) => ({
      id: page.id || uid("page"),
      name: page.name || "Page",
      route: page.route || "/",
      root: normalizeNode(page.root || { type: "page" }),
    }));
  return {
    schemaVersion: p.schemaVersion || 1,
    id: p.id || null,
    locale: normalizeLocale(p.locale),
    name: p.name || "Untitled project",
    theme: {
      name: p.theme?.name || "Spanstack",
      tokens: clone(p.theme?.tokens || defaultTheme().tokens),
      dark: p.theme?.dark ?? { colors: {}, enabled: true },
    },
    pages,
    components: clone(p.components || []),
    assets: clone(p.assets || []),
  };
}

export function blankPage(name = "Home", route = "/") {
  return {
    id: uid("page"), name, route,
    root: normalizeNode({
      type: "page", name: "Page",
      styles: { display: "flex", flexDirection: "column", gap: "16px", padding: "24px",
        fontFamily: "Inter, system-ui, sans-serif", color: "$colors.text",
        background: "$colors.background", minHeight: "100%" },
      children: [],
    }),
  };
}

export function defaultTheme() {
  return {
    name: "Spanstack",
    dark: true,
    tokens: {
      colors: {
        primary: "#6366F1", secondary: "#8B5CF6", accent: "#06B6D4",
        background: "#101426", surface: "#161B33", text: "#F8FAFC",
        muted: "#94A3C0", border: "#2A3160",
      },
      typography: {
        fontFamily: "Inter, system-ui, sans-serif",
        headingFamily: "Space Grotesk, Inter, sans-serif",
        baseSize: "16px", headingSize: "40px",
      },
      spacing: { xs: "4px", sm: "8px", md: "16px", lg: "24px", xl: "48px" },
      radius: { sm: "6px", md: "10px", lg: "16px" },
      shadows: { card: "0 10px 30px rgba(0,0,0,.35)" },
    },
  };
}

/** Client-side project used for local mode / when create returns no body. */
export const DEFAULT_LOCALE = "en";
export const SUPPORTED_LOCALES = ["en", "es", "ar", "fa", "ps"];
const RTL_LOCALES = new Set(["ar", "fa", "ps", "ur", "he", "yi", "dv", "ckb", "sd", "ug"]);
export function normalizeLocale(locale) {
  const base = String(locale || "").trim().toLowerCase().replace(/_/g, "-").split("-")[0];
  return SUPPORTED_LOCALES.includes(base) ? base : DEFAULT_LOCALE;
}
export function directionFor(locale) {
  return RTL_LOCALES.has(normalizeLocale(locale)) ? "rtl" : "ltr";
}

export function blankProject(name = "Untitled project", template = "blank", locale = DEFAULT_LOCALE) {
  const page = blankPage();
  if (template === "landing") page.root = landingRoot();
  return {
    schemaVersion: 1, id: null, name, locale: normalizeLocale(locale),
    theme: defaultTheme(), pages: [page], components: [], assets: [],
  };
}

function landingRoot() {
  const node = (type, name, props, styles, children = []) =>
    normalizeNode({ type, name, props, styles, children });
  return node("page", "Page",
    {}, { display: "flex", flexDirection: "column", gap: "24px", padding: "32px",
      fontFamily: "Inter, system-ui, sans-serif", color: "$colors.text",
      background: "$colors.background", minHeight: "100%" }, [
      node("navbar", "Navbar", { brand: "Spanstack" },
        { display: "flex", justifyContent: "space-between", alignItems: "center" }, [
          node("heading", "Brand", { text: "Spanstack", level: 3 }, { margin: "0" }),
          node("button", "CTA", { text: "Get started" },
            { background: "$colors.primary", color: "#FFFFFF", border: "none",
              padding: "10px 18px", borderRadius: "$radius.md", cursor: "pointer" }),
        ]),
      node("section", "Hero", {},
        { display: "flex", flexDirection: "column", gap: "16px", alignItems: "flex-start",
          padding: "48px 0" }, [
          node("heading", "Headline", { text: "Build Anything. Connect Everything.", level: 1 },
            { fontSize: "$typography.headingSize", margin: "0",
              fontFamily: "$typography.headingFamily" }),
          node("paragraph", "Subhead",
            { text: "Design visually, generate clean code for any stack." },
            { color: "$colors.muted", maxWidth: "560px" }),
          node("button", "Primary action", { text: "Start building" },
            { background: "$colors.primary", color: "#FFFFFF", border: "none",
              padding: "12px 22px", borderRadius: "$radius.md", cursor: "pointer" }),
        ]),
    ]);
}

/* ---------------- rendering node tree -> HTML string ---------------- */

const TAG_MAP = {
  page: "main", container: "div", section: "section", div: "div", row: "div",
  column: "div", grid: "div", card: "article", navbar: "nav", header: "header",
  footer: "footer", main: "main", aside: "aside", list: "ul", listItem: "li",
  "list-item": "li", form: "form", table: "table", label: "label",
  paragraph: "p", text: "span", span: "span", link: "a", button: "button",
  badge: "span", divider: "hr", spacer: "div", icon: "span",
};
const VOID_TAGS = new Set(["hr", "img", "input", "br"]);

export function mockValue(prop, schema) {
  const kind = schema?.kind;
  if (kind === "number") return 42;
  if (kind === "boolean") return true;
  if (kind === "color") return "#06B6D4";
  if (/title|heading|name|text|content|label/i.test(prop)) return "Sample title";
  if (/price|amount/i.test(prop)) return "$49";
  if (/email/i.test(prop)) return "user@example.com";
  if (/url|href|src|image/i.test(prop)) return "https://example.com";
  return `Sample ${prop}`;
}

function textProp(props) {
  for (const key of ["text", "content", "label", "title", "value", "children"]) {
    if (props?.[key] != null && typeof props[key] !== "object") return String(props[key]);
  }
  return "";
}

function substituteProps(value, props) {
  return String(value ?? "").replace(/\{\{\s*([\w-]+)\s*\}\}/g,
    (_, key) => (props?.[key] != null ? String(props[key]) : ""));
}

/**
 * Render one node to an HTML string. All prop text is escaped; URL props are
 * scheme-checked; styles sanitized. ctx: {breakpoint, preview, selectedId,
 * catalog: Map<type,def>, customComponents: [{id,name,root,props}]}.
 */
export function renderNodeHtml(node, ctx = {}) {
  if (!node) return "";
  const preview = !!ctx.preview;
  if (node.hidden && preview) return "";

  // Custom component instance: expand its saved subtree, {{prop}} substituted.
  const custom = (ctx.customComponents || []).find(
    (c) => node.type === `custom:${c.id}` || node.type === c.id && c.root);
  if (custom?.root) {
    const expanded = clone(custom.root);
    walkNodes(expanded, (n) => {
      for (const [k, v] of Object.entries(n.props || {})) {
        if (typeof v === "string") n.props[k] = substituteProps(v, node.props);
      }
    });
    // Inner ids are namespaced under the instance id so canvas selection
    // of any part resolves back to the instance node in the parent UI.
    walkNodes(expanded, (n) => { n.id = `${node.id}::${n.id}`; });
    expanded.id = node.id;
    expanded.hidden = node.hidden;
    expanded.styles = { ...expanded.styles, ...node.styles };
    expanded.responsive = node.responsive;
    return renderNodeHtml(expanded, { ...ctx, customComponents: [] });
  }

  const props = node.props || {};
  const bindings = node.bindings || {};
  const boundProps = Object.keys(bindings).filter((k) => !k.startsWith("_") && k !== "list");
  const listBinding = bindings._list || bindings.list;
  const def = ctx.catalog?.get?.(node.type);
  const styles = { ...effectiveStyles(node, ctx.breakpoint || "desktop") };
  if (node.hidden && !preview) { styles.opacity = "0.35"; styles.outline = "1px dashed #F59E0B"; }

  let tag = TAG_MAP[node.type] || "div";
  if (node.type === "heading") {
    const level = Math.min(6, Math.max(1, Number(props.level) || 2));
    tag = `h${level}`;
  }
  if (node.type === "image") tag = "img";
  if (node.type === "input" || node.type === "checkbox") tag = "input";
  if (node.type === "textarea") tag = "textarea";
  if (node.type === "select") tag = "select";

  const attrs = [`data-ss-id="${escapeAttr(node.id)}"`,
    `data-ss-type="${escapeAttr(node.type)}"`];
  if (node.locked) attrs.push('data-ss-locked="1"');
  if (!preview && ctx.selectedId === node.id) attrs.push('data-ss-selected="1"');
  const css = stylesToCss(styles);
  if (css) attrs.push(`style="${escapeAttr(css)}"`);
  if (props.className) attrs.push(`class="${escapeAttr(props.className)}"`);

  // Mock-bound props: show sample data instead of the static value.
  const displayProps = { ...props };
  for (const prop of boundProps) {
    displayProps[prop] = mockValue(prop, def?.propSchema?.[prop]);
  }
  const badge = !preview && (boundProps.length || listBinding)
    ? '<span data-ss-badge="1" title="Mock data preview">mock</span>' : "";

  if (tag === "img") {
    const src = boundProps.includes("src") ? "" : safeUrl(displayProps.src || displayProps.url);
    const alt = displayProps.alt || "";
    const placeholder = src === "#" || !src
      ? ` alt="${escapeAttr(alt || "Image")}"` : ` src="${escapeAttr(src)}" alt="${escapeAttr(alt)}"`;
    return `<img ${attrs.join(" ")}${placeholder}>${badge}`;
  }
  if (tag === "input") {
    const type = node.type === "checkbox" ? "checkbox"
      : ["text", "email", "password", "number", "tel", "url", "date", "search"]
        .includes(props.inputType || props.type) ? (props.inputType || props.type) : "text";
    const ph = displayProps.placeholder ? ` placeholder="${escapeAttr(displayProps.placeholder)}"` : "";
    const val = displayProps.value && type !== "password"
      ? ` value="${escapeAttr(displayProps.value)}"` : "";
    return `<input ${attrs.join(" ")} type="${type}"${ph}${val}>${badge}`;
  }
  if (VOID_TAGS.has(tag)) return `<${tag} ${attrs.join(" ")}>${badge}`;

  if (tag === "a") attrs.push(`href="${escapeAttr(safeUrl(displayProps.href || displayProps.url))}"`);
  if (tag === "form") {
    const action = node.events?.submit?.endpoint || props.action || props.endpoint;
    if (action) attrs.push(`data-ss-submit="${escapeAttr(action)}"`);
  }
  if (tag === "button" && props.buttonType) {
    attrs.push(`type="${escapeAttr(props.buttonType === "submit" ? "submit" : "button")}"`);
  }
  if (tag === "select") {
    const options = Array.isArray(props.options) ? props.options
      : String(props.options || "").split(",").map((s) => s.trim()).filter(Boolean);
    const opts = options.map((o) =>
      `<option>${escapeHtml(typeof o === "object" ? o.label ?? o.value : o)}</option>`).join("");
    return `<select ${attrs.join(" ")}>${opts}</select>${badge}`;
  }
  if (tag === "textarea") {
    const ph = displayProps.placeholder ? ` placeholder="${escapeAttr(displayProps.placeholder)}"` : "";
    return `<textarea ${attrs.join(" ")}${ph}>${escapeHtml(textProp(displayProps))}</textarea>${badge}`;
  }

  let inner = "";
  const text = textProp(displayProps);
  const children = node.children || [];
  if (listBinding && children.length) {
    // Repeat the template child with mock rows.
    inner = [0, 1, 2].map(() => renderNodeHtml(reid(children[0]), ctx)).join("");
    // Keep template selectable: first copy carries the real id.
    inner = inner.replace(/data-ss-id="[^"]*"/, `data-ss-id="${escapeAttr(children[0].id)}"`);
  } else {
    inner = children.map((child) => renderNodeHtml(child, ctx)).join("");
  }
  if (text && !children.length) inner = escapeHtml(text);
  else if (text && children.length && ["button", "link", "badge", "label"].includes(node.type)) {
    inner = escapeHtml(text) + inner;
  }
  if (!inner && !preview && (def?.container || ["container", "section", "row", "column", "grid", "card", "page"].includes(node.type))) {
    inner = `<span data-ss-empty="1">${escapeHtml(node.name || node.type)} — drop components here</span>`;
  }
  return `<${tag} ${attrs.join(" ")}>${badge}${inner}</${tag}>`;
}

const CANVAS_BASE_CSS = `
*{box-sizing:border-box}body{margin:0;font-family:Inter,system-ui,sans-serif}
img{max-width:100%}a{color:var(--ss-colors-primary,#6366F1)}
[data-ss-badge]{position:absolute;top:2px;right:2px;z-index:5;background:#06B6D4;color:#101426;
font:600 10px Inter,sans-serif;padding:1px 6px;border-radius:8px;pointer-events:none}
[data-ss-empty]{display:block;padding:18px;border:1.5px dashed #64748B;border-radius:10px;
color:#64748B;font:12px Inter,sans-serif;text-align:center}
.ss-edit [data-ss-id]{position:relative;cursor:pointer}
.ss-edit [data-ss-id]:hover{outline:1.5px solid rgba(6,182,212,.75);outline-offset:1px}
.ss-edit [data-ss-selected]{outline:2px solid #6366F1!important;outline-offset:1px}
.ss-drop-before{box-shadow:0 -3px 0 #06B6D4!important}
.ss-drop-after{box-shadow:0 3px 0 #06B6D4!important}
.ss-drop-inside{outline:2px dashed #8B5CF6!important;outline-offset:-2px}
`;

// Inline bridge script for the sandboxed canvas iframe. Selection, hover and
// HTML5 drop targets are reported to the parent via postMessage; the parent
// validates event.source. No project data is interpolated into this script.
const CANVAS_SCRIPT = `
(function(){
  var preview = document.body.dataset.preview === "1";
  function send(msg){ parent.postMessage(Object.assign({source:"spanstack-visual"}, msg), "*"); }
  function nodeOf(el){ return el && el.closest ? el.closest("[data-ss-id]") : null; }
  document.addEventListener("click", function(ev){
    var a = ev.target.closest && ev.target.closest("a");
    if (a) ev.preventDefault();
    if (preview) return;
    var n = nodeOf(ev.target);
    if (n) { ev.preventDefault(); send({type:"select", id:n.dataset.nxId}); }
  }, true);
  document.addEventListener("submit", function(ev){ ev.preventDefault();
    if (preview) send({type:"submit", endpoint:(ev.target.dataset||{}).nxSubmit||""}); });
  if (!preview) {
    document.addEventListener("mouseover", function(ev){
      var n = nodeOf(ev.target); if (n) send({type:"hover", id:n.dataset.nxId}); });
    var clear = function(){ document.querySelectorAll(".ss-drop-before,.ss-drop-after,.ss-drop-inside")
      .forEach(function(el){ el.classList.remove("ss-drop-before","ss-drop-after","ss-drop-inside"); }); };
    var positionFor = function(ev, el){
      var r = el.getBoundingClientRect(); var y = (ev.clientY - r.top) / Math.max(1, r.height);
      var container = ["page","container","section","row","column","grid","card","form","navbar","header","footer","main","list"].indexOf(el.dataset.nxType) >= 0;
      if (container && y > 0.25 && y < 0.75) return "inside";
      return y < 0.5 ? "before" : "after"; };
    document.addEventListener("dragover", function(ev){
      var n = nodeOf(ev.target); if (!n) return; ev.preventDefault();
      ev.dataTransfer.dropEffect = "copy"; clear();
      n.classList.add("ss-drop-" + positionFor(ev, n)); });
    document.addEventListener("dragleave", function(ev){ if (!ev.relatedTarget) clear(); });
    document.addEventListener("drop", function(ev){
      var n = nodeOf(ev.target); if (!n) return; ev.preventDefault();
      var pos = positionFor(ev, n); clear();
      send({type:"drop", id:n.dataset.nxId, position:pos,
        data: ev.dataTransfer.getData("application/x-spanstack-visual") || ""}); });
  }
  var ticking = false;
  document.addEventListener("scroll", function(){
    if (ticking) return; ticking = true;
    requestAnimationFrame(function(){ ticking = false;
      send({type:"scroll", y: window.scrollY}); });
  }, true);
  send({type:"ready"});
})();
`;

/** True when a theme (bool or {colors,enabled} shape) is in dark mode. */
export function isDarkTheme(theme) {
  if (!theme) return true;
  if (typeof theme.dark === "boolean") return theme.dark;
  if (theme.dark && typeof theme.dark === "object") {
    if (typeof theme.dark.enabled === "boolean") return theme.dark.enabled;
    return /dark/i.test(theme.name || "");
  }
  return true;
}

/** Full srcdoc document for the canvas iframe. */
export function renderDocument(page, theme, ctx = {}) {
  const vars = tokensToCssText(theme);
  const dark = theme?.dark === true || theme?.dark?.enabled === true ||
    (theme?.dark && typeof theme.dark === "object" && theme.dark.enabled === undefined &&
      /dark/i.test(theme?.name || ""));
  const body = renderNodeHtml(page?.root, ctx);
  const scroll = Number(ctx.scrollY) > 0 ? Math.floor(Number(ctx.scrollY)) : 0;
  const locale = normalizeLocale(ctx.locale);
  return `<!DOCTYPE html><html lang="${locale}" dir="${directionFor(locale)}"><head><meta charset="utf-8">` +
    `<meta name="viewport" content="width=device-width, initial-scale=1">` +
    `<style>:root{${vars}}${CANVAS_BASE_CSS}` +
    `body{background:var(--ss-colors-background,${dark ? "#101426" : "#F8FAFC"});` +
    `color:var(--ss-colors-text,${dark ? "#F8FAFC" : "#101426"})}</style></head>` +
    `<body class="${ctx.preview ? "ss-preview" : "ss-edit"}" data-preview="${ctx.preview ? 1 : 0}">` +
    `${body}<script>window.scrollTo(0,${scroll});</script>` +
    `<script>${CANVAS_SCRIPT}</script></body></html>`;
}

/* ---------------- fallback catalog (local mode, API absent) ---------------- */

const T = (def, extra = {}) => ({ kind: "text", default: def, ...extra });
export const FALLBACK_COMPONENTS = [
  { type: "container", label: "Container", category: "Layout", container: true,
    propSchema: {}, defaultStyles: { display: "flex", flexDirection: "column", gap: "12px", padding: "16px" } },
  { type: "section", label: "Section", category: "Layout", container: true,
    propSchema: {}, defaultStyles: { display: "flex", flexDirection: "column", gap: "16px", padding: "32px 16px" } },
  { type: "row", label: "Row", category: "Layout", container: true,
    propSchema: {}, defaultStyles: { display: "flex", flexDirection: "row", gap: "12px", alignItems: "center" } },
  { type: "column", label: "Column", category: "Layout", container: true,
    propSchema: {}, defaultStyles: { display: "flex", flexDirection: "column", gap: "12px" } },
  { type: "grid", label: "Grid", category: "Layout", container: true,
    propSchema: {}, defaultStyles: { display: "grid", gridTemplateColumns: "repeat(3, 1fr)", gap: "16px" } },
  { type: "card", label: "Card", category: "Layout", container: true,
    propSchema: { title: T("Card title") },
    defaultStyles: { background: "$colors.surface", borderRadius: "$radius.lg", padding: "20px",
      display: "flex", flexDirection: "column", gap: "8px" } },
  { type: "heading", label: "Heading", category: "Content", container: false,
    propSchema: { text: T("Heading"), level: { kind: "number", default: 2 } },
    defaultStyles: { margin: "0", fontFamily: "$typography.headingFamily" } },
  { type: "paragraph", label: "Paragraph", category: "Content", container: false,
    propSchema: { text: { kind: "textarea", default: "Write something…" } },
    defaultStyles: { margin: "0", color: "$colors.muted", lineHeight: "1.6" } },
  { type: "button", label: "Button", category: "Content", container: false,
    propSchema: { text: T("Button") },
    defaultStyles: { background: "$colors.primary", color: "#FFFFFF", border: "none",
      padding: "10px 18px", borderRadius: "$radius.md", cursor: "pointer" } },
  { type: "link", label: "Link", category: "Content", container: false,
    propSchema: { text: T("Link"), href: T("/") }, defaultStyles: {} },
  { type: "image", label: "Image", category: "Media", container: false,
    propSchema: { src: T(""), alt: T("Image") },
    defaultStyles: { width: "100%", borderRadius: "$radius.md" } },
  { type: "badge", label: "Badge", category: "Content", container: false,
    propSchema: { text: T("New") },
    defaultStyles: { background: "$colors.accent", color: "#101426", padding: "2px 10px",
      borderRadius: "999px", fontSize: "12px", fontWeight: "600" } },
  { type: "divider", label: "Divider", category: "Layout", container: false,
    propSchema: {}, defaultStyles: { border: "none", borderTop: "1px solid $colors.border", width: "100%" } },
  { type: "navbar", label: "Navbar", category: "Navigation", container: true,
    propSchema: { brand: T("Spanstack") },
    defaultStyles: { display: "flex", justifyContent: "space-between", alignItems: "center", padding: "12px 16px" } },
  { type: "footer", label: "Footer", category: "Navigation", container: true,
    propSchema: { text: T("© Spanstack") },
    defaultStyles: { padding: "24px 16px", color: "$colors.muted" } },
  { type: "form", label: "Form", category: "Forms", container: true,
    propSchema: {}, defaultStyles: { display: "flex", flexDirection: "column", gap: "12px" } },
  { type: "label", label: "Label", category: "Forms", container: false,
    propSchema: { text: T("Label") }, defaultStyles: { fontWeight: "600" } },
  { type: "input", label: "Input", category: "Forms", container: false,
    propSchema: { placeholder: T("Type here"),
      inputType: { kind: "select", default: "text",
        options: ["text", "email", "password", "number", "tel", "url", "date"] } },
    defaultStyles: { padding: "10px 12px", borderRadius: "$radius.md",
      border: "1px solid $colors.border", background: "$colors.surface", color: "$colors.text" } },
  { type: "textarea", label: "Textarea", category: "Forms", container: false,
    propSchema: { placeholder: T("Your message") },
    defaultStyles: { padding: "10px 12px", borderRadius: "$radius.md", minHeight: "96px",
      border: "1px solid $colors.border", background: "$colors.surface", color: "$colors.text" } },
  { type: "select", label: "Select", category: "Forms", container: false,
    propSchema: { options: T("One, Two, Three") },
    defaultStyles: { padding: "10px 12px", borderRadius: "$radius.md" } },
  { type: "checkbox", label: "Checkbox", category: "Forms", container: false,
    propSchema: {}, defaultStyles: {} },
  { type: "list", label: "List", category: "Content", container: true,
    propSchema: {}, defaultStyles: { display: "flex", flexDirection: "column", gap: "8px", margin: "0", paddingLeft: "20px" } },
  { type: "listItem", label: "List item", category: "Content", container: false,
    propSchema: { text: T("List item") }, defaultStyles: {} },
];
export const FALLBACK_THEMES = [defaultTheme(), {
  name: "Spanstack Light", dark: false,
  tokens: { ...defaultTheme().tokens, colors: {
    primary: "#6366F1", secondary: "#8B5CF6", accent: "#06B6D4",
    background: "#F8FAFC", surface: "#FFFFFF", text: "#101426",
    muted: "#64748B", border: "#C3CBF0" } },
}];
