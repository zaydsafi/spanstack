// Spanstack Studio Visual Development pure model (static/visual-model.js).
// Run: node --test packages/spanstack-frontend/js/tests/*.test.js
import assert from "node:assert/strict";
import test from "node:test";

import {
  FALLBACK_COMPONENTS, History, addNode, blankProject, createNode,
  duplicateNode, effectiveStyles, escapeHtml, findNode, findParent,
  flattenTokenList, indentNode, moveNode, moveSibling, normalizeCatalog,
  normalizeNode, normalizeProject, normalizeProjectList, nodePath,
  outdentNode, propDefaults, reid, removeNode, renderDocument,
  renderNodeHtml, safeUrl, setToken, stylesToCss, tokensToCssVars,
  unwrap, updateNode, withStyle,
} from "../../../spanstack-studio/src/spanstack_studio/static/visual-model.js";

function tree() {
  const a = createNode("heading", null, { props: { text: "A", level: 1 } });
  const b = createNode("paragraph", null, { props: { text: "B" } });
  const box = createNode("container", null, { children: [b] });
  const root = createNode("page", null, { children: [a, box] });
  return { root, a, b, box };
}

test("find/parent/path", () => {
  const { root, a, b, box } = tree();
  assert.equal(findNode(root, b.id).props.text, "B");
  assert.equal(findParent(root, b.id).id, box.id);
  assert.deepEqual(nodePath(root, b.id).map((n) => n.id), [root.id, box.id, b.id]);
  assert.deepEqual(nodePath(root, "missing"), []);
  assert.equal(findNode(root, a.id).type, "heading");
});

test("add/update/remove are immutable-ish", () => {
  const { root, box } = tree();
  const added = addNode(root, box.id, createNode("button"));
  assert.equal(findNode(added, box.id).children.length, 2);
  assert.equal(findNode(root, box.id).children.length, 1); // original untouched
  const updated = updateNode(added, box.id, (n) => { n.name = "Renamed"; });
  assert.equal(findNode(updated, box.id).name, "Renamed");
  const removed = removeNode(updated, box.id);
  assert.equal(findNode(removed, box.id), null);
  assert.equal(removeNode(root, root.id), root); // root protected
});

test("duplicate re-ids subtree and inserts after original", () => {
  const { root, box, b } = tree();
  const { root: next, newId } = duplicateNode(root, box.id);
  assert.ok(newId && newId !== box.id);
  const copy = findNode(next, newId);
  assert.equal(copy.children.length, 1);
  assert.notEqual(copy.children[0].id, b.id);
  const ids = next.children.map((c) => c.id);
  assert.equal(ids[ids.indexOf(box.id) + 1], newId);
  assert.equal(duplicateNode(root, root.id).newId, null);
});

test("moveNode before/after/inside + cycle guard", () => {
  const { root, a, b, box } = tree();
  const inside = moveNode(root, a.id, box.id, "inside");
  assert.deepEqual(findNode(inside, box.id).children.map((c) => c.id), [b.id, a.id]);
  const before = moveNode(root, box.id, a.id, "before");
  assert.deepEqual(before.children.map((c) => c.id), [box.id, a.id]);
  assert.equal(moveNode(root, box.id, b.id, "inside"), root); // cycle refused
  assert.equal(moveNode(root, root.id, a.id, "after"), root);
});

test("moveSibling / indent / outdent", () => {
  const { root, a, b, box } = tree();
  assert.deepEqual(moveSibling(root, a.id, 1).children.map((c) => c.id), [box.id, a.id]);
  assert.equal(moveSibling(root, a.id, -1), root);
  const indented = indentNode(root, box.id);
  assert.equal(findParent(indented, box.id).id, a.id);
  const outdented = outdentNode(root, b.id);
  assert.deepEqual(outdented.children.map((c) => c.id), [a.id, box.id, b.id]);
});

test("breakpoint style cascade + withStyle layers", () => {
  const node = normalizeNode({
    type: "container",
    styles: { padding: "24px", color: "red" },
    responsive: { tablet: { padding: "16px" }, mobile: { color: "blue" } },
  });
  assert.equal(effectiveStyles(node, "desktop").padding, "24px");
  assert.equal(effectiveStyles(node, "tablet").padding, "16px");
  assert.equal(effectiveStyles(node, "mobile").padding, "16px"); // cascades
  assert.equal(effectiveStyles(node, "mobile").color, "blue");
  const edited = withStyle(node, "mobile", "padding", "8px");
  assert.equal(edited.responsive.mobile.padding, "8px");
  assert.equal(edited.styles.padding, "24px"); // desktop layer untouched
  assert.equal(withStyle(edited, "mobile", "padding", "").responsive.mobile.padding, undefined);
});

test("History undo/redo with cap and dedupe", () => {
  const h = new History(3);
  h.reset({ v: 0 });
  h.push({ v: 1 }); h.push({ v: 1 }); // duplicate ignored
  h.push({ v: 2 }); h.push({ v: 3 });
  assert.equal(h.stack.length, 3);
  assert.deepEqual(h.undo(), { v: 2 });
  assert.equal(h.canRedo, true);
  assert.deepEqual(h.redo(), { v: 3 });
  h.undo(); h.push({ v: 9 }); // new branch clears redo
  assert.equal(h.canRedo, false);
  assert.deepEqual(h.current(), { v: 9 });
});

test("escaping, safeUrl, style sanitization", () => {
  assert.equal(escapeHtml('<img src=x onerror="pwn">'),
    "&lt;img src=x onerror=&quot;pwn&quot;&gt;");
  assert.equal(safeUrl("javascript:alert(1)"), "#");
  assert.equal(safeUrl("https://example.com/x"), "https://example.com/x");
  assert.equal(safeUrl("/about"), "/about");
  assert.equal(safeUrl("data:text/html,<script>"), "#");
  assert.equal(stylesToCss({ color: "red; } body{display:none", fontSize: "16px" }),
    "font-size:16px");
  assert.equal(stylesToCss({ background: "$colors.primary" }),
    "background:var(--ss-colors-primary)");
  assert.equal(stylesToCss({ background: "url(javascript:alert(1))" }), "");
});

test("tokens -> CSS vars, flatten, setToken", () => {
  const vars = tokensToCssVars({ tokens: { colors: { primary: "#6366F1" },
    radius: { md: "10px" } } });
  assert.equal(vars["--ss-colors-primary"], "#6366F1");
  assert.equal(vars["--ss-radius-md"], "10px");
  assert.deepEqual(flattenTokenList({ colors: { primary: "#fff" } }),
    [{ path: "colors.primary", value: "#fff" }]);
  const next = setToken({ colors: { primary: "#000" } }, "colors.primary", "#111");
  assert.equal(next.colors.primary, "#111");
});

test("propDefaults from schema + defaultProps override", () => {
  const def = { propSchema: { text: { kind: "text", default: "Hi" },
      level: { kind: "number", default: 2 } }, defaultProps: { level: 1 } };
  assert.deepEqual(propDefaults(def), { text: "Hi", level: 1 });
  const node = createNode("heading", def);
  assert.equal(node.props.text, "Hi");
  assert.deepEqual(node.responsive, { tablet: {}, mobile: {} });
});

test("renderNodeHtml escapes text props and checks URLs", () => {
  const evil = createNode("paragraph", null,
    { props: { text: '<script>alert(1)</script>' } });
  const html = renderNodeHtml(evil, {});
  assert.doesNotMatch(html, /<script>/);
  assert.match(html, /&lt;script&gt;/);
  const link = createNode("link", null,
    { props: { text: "x", href: "javascript:alert(1)" } });
  assert.match(renderNodeHtml(link, {}), /href="#"/);
  const img = createNode("image", null, { props: { src: "https://e.com/a.png", alt: 'a"b' } });
  assert.match(renderNodeHtml(img, {}), /alt="a&quot;b"/);
});

test("render: heading level, hidden, selected, breakpoint styles", () => {
  const h = createNode("heading", null, { props: { text: "T", level: 9 } });
  assert.match(renderNodeHtml(h, {}), /^<h6 /);
  const node = normalizeNode({ type: "container", hidden: true,
    styles: { padding: "24px" }, responsive: { mobile: { padding: "8px" } } });
  assert.equal(renderNodeHtml(node, { preview: true }), "");
  assert.match(renderNodeHtml(node, {}), /opacity:0\.35/);
  assert.match(renderNodeHtml(node, { breakpoint: "mobile" }), /padding:8px/);
  assert.match(renderNodeHtml(node, { selectedId: node.id }), /data-ss-selected="1"/);
});

test("render: bindings show mock data + badge; list repeats template", () => {
  const title = createNode("heading", null, { props: { text: "Real" } });
  title.bindings = { text: { endpoint: "/api/posts", jsonPath: "data.title" } };
  const html = renderNodeHtml(title, {});
  assert.match(html, /Sample title/);
  assert.match(html, /data-ss-badge/);
  assert.doesNotMatch(renderNodeHtml(title, { preview: true }), /data-ss-badge/);

  const item = createNode("listItem", null, { props: { text: "Item" } });
  const list = createNode("list", null, { children: [item] });
  list.bindings = { _list: { endpoint: "/api/items", jsonPath: "data" } };
  const listHtml = renderNodeHtml(list, {});
  assert.equal((listHtml.match(/<li /g) || []).length, 3);
  assert.match(listHtml, new RegExp(`data-ss-id="${item.id}"`));
});

test("render: custom component instance expands with prop substitution", () => {
  const defRoot = createNode("card", null, { children: [
    createNode("heading", null, { props: { text: "{{title}}" } })] });
  const instance = createNode("custom:cmp1", null, { props: { title: "Hello <b>" } });
  const html = renderNodeHtml(instance,
    { customComponents: [{ id: "cmp1", name: "Card", root: defRoot }] });
  assert.match(html, /Hello &lt;b&gt;/);
  assert.match(html, new RegExp(`data-ss-id="${instance.id}"`));
});

test("renderDocument: theme vars, edit script, no prop injection", () => {
  const project = blankProject("Demo", "landing");
  const doc = renderDocument(project.pages[0], project.theme, {});
  assert.match(doc, /--ss-colors-primary:#6366F1/);
  assert.match(doc, /spanstack-visual/);
  assert.match(doc, /Build Anything\. Connect Everything\./);
  const evil = blankProject("x");
  evil.pages[0].root.children = [createNode("paragraph", null,
    { props: { text: "</script><script>alert(1)</script>" } })];
  const evilDoc = renderDocument(evil.pages[0], evil.theme, {});
  assert.equal((evilDoc.match(/<script>/g) || []).length, 2); // only bridge scripts
});

test("envelope normalization: data wrapper and bare payloads", () => {
  assert.deepEqual(unwrap({ data: { a: 1 } }), { a: 1 });
  assert.deepEqual(unwrap({ a: 1 }), { a: 1 });
  const catalog = normalizeCatalog({ data: {
    components: [{ type: "button", label: "Button" }, { label: "no type" }],
    blocks: [{ id: "hero", label: "Hero", root: { type: "section" } }],
    themes: [{ name: "Spanstack", tokens: {}, dark: true }],
  } });
  assert.equal(catalog.components.length, 1);
  assert.equal(catalog.components[0].category, "General");
  assert.equal(catalog.blocks[0].label, "Hero");
  assert.deepEqual(normalizeProjectList({ data: [{ id: "1", name: "A" }] }),
    [{ id: "1", name: "A", updatedAt: null }]);
  assert.equal(normalizeProjectList({ projects: [{ id: "2" }] })[0].name, "Untitled");
});

test("normalizeProject fills defaults; blank/landing templates", () => {
  const p = normalizeProject({ data: { id: "p1", name: "Site",
    pages: [{ id: "pg", name: "Home", route: "/", root: { type: "page" } }] } });
  assert.equal(p.schemaVersion, 1);
  assert.deepEqual(p.theme.dark, { colors: {}, enabled: true });
  assert.ok(p.theme.tokens.colors.primary);
  assert.equal(p.pages[0].root.children.length, 0);
  const landing = blankProject("L", "landing");
  assert.ok(findNode(landing.pages[0].root, landing.pages[0].root.children[1].id));
  assert.match(renderNodeHtml(landing.pages[0].root, {}), /Start building/);
  assert.equal(normalizeProject(null), null);
});

test("reid + fallback catalog sanity", () => {
  const { root, b } = tree();
  const copy = reid(root);
  assert.notEqual(copy.id, root.id);
  assert.equal(findNode(copy, b.id), null);
  assert.ok(FALLBACK_COMPONENTS.length >= 20);
  for (const def of FALLBACK_COMPONENTS) {
    assert.ok(def.type && def.label && def.category, def.type);
    const node = createNode(def.type, def);
    assert.ok(renderNodeHtml(node, {}).includes(`data-ss-type="${def.type}"`));
  }
});
