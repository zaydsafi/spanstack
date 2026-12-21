# Spanstack Visual Development — Milestone 8

**Build Anything. Connect Everything.**

Milestone 8 adds the visual website/application builder backend
(`spanstack-visual`, stdlib-only), its Studio API (`/api/visual/*`), the
`spanstack visual` CLI, and code generation to HTML, React, Next.js,
Vue, Nuxt, Angular and Svelte. The drag-and-drop builder UI lives in
Spanstack Studio on top of this API.

Honest status up front:

| Target | Status |
| --- | --- |
| HTML site | **TESTED-RUNNABLE** — served in tests; form + data-binding endpoints exercised against a test API |
| React / Next / Vue / Nuxt / Angular / Svelte | **COMPILE-CHECKED** 2026-12-21 — all six built + strict-typechecked from a representative document (React 19/Vite 8, Vue 3.5, Next 16, Nuxt 4, Angular 22 ngc, Svelte 5); browser runtime unverified, host scaffolding required |
| Tailwind / Bootstrap styling | HTML + React; other targets report it unsupported and generate CSS |
| Component-per-file | React + Vue; other targets expand custom components inline |
| Database visual manager, visual logic/workflows | PLANNED (Milestone 9+) |

The Spanstack name, domains and package namespaces have **not** been
trademark-checked or legally cleared (brief §0.8).

## Document model (schemaVersion 1)

A project is plain JSON:

```json
{
  "schemaVersion": 1,
  "id": "my-site",
  "name": "My Site",
  "theme": {
    "name": "spanstack-dark",
    "tokens": {"colors": {}, "typography": {}, "spacing": {},
               "radius": {}, "shadows": {}},
    "dark": {"colors": {}}
  },
  "pages": [{"id": "home", "name": "Home", "route": "/", "root": {}}],
  "components": [{"id": "banner", "name": "Banner", "propsSchema": {},
                  "slots": ["default"], "root": {}}],
  "assets": []
}
```

A node is `{id, type, name?, props, styles, responsive: {tablet,
mobile}, children, bindings, events, hidden?, locked?}`. Validation
errors carry a JSON path (`pages[0].root.children[2].type`).
`migrate_project` upgrades v0 documents (single `page`, no
responsive/bindings) and rejects newer schema versions.

Node patch operations are pure functions (`apply_patch`):
`add {parentId, node, index?}`, `move {nodeId, newParentId, index?}`,
`update {nodeId, patch}` (dict fields merge), `delete {nodeId}`,
`duplicate {nodeId}`. Locked nodes refuse update/move/delete; the
page root refuses move/delete. `DocumentHistory` provides undo/redo
over immutable documents; version snapshots are stored by the
service (see below).

## Component library

`GET /api/visual/components` returns the registry the builder renders
its palette/inspector from: every type declares a category, a prop
schema (`{prop: {type, default, options?}}`), default props/styles
and whether it accepts children.

- **Layout:** section, container, grid, flex, columns, divider, spacer
- **Content:** heading, text, image, video, icon, button, link, badge,
  card, list, table
- **Navigation:** navbar, sidebar, breadcrumb, tabs, pagination
- **Forms:** form, input, textarea, select, checkbox, radio, switch,
  date, file, submit
- **Feedback:** alert, modal, toast, progress
- **Data:** stat, chart (static bars; wire a chart library for
  interactivity — reported in the generation report)

Block templates (brand-styled node trees, fresh ids per insert):
`hero`, `features`, `pricing`, `login`, `dashboard-shell`,
`blog-list`.

### Custom components

Definitions live in the project (`components`) or shared across the
workspace (`.spanstack/visual/components.json`). An **instance** is a
node of type **`custom:<id>`**; its `props` override the definition's
prop defaults and its `children` fill the definition's `slot` node.
Inside the definition tree, `{{propName}}` placeholders in text props
are substituted with instance values at generation time. With
component-per-file (React/Vue) each definition becomes its own file
with typed props (`interface BannerProps` / `defineProps`) and
instances render as component tags.

## Themes and tokens

Presets: `spanstack-dark` (brand: Midnight Navy `#101426`, Spanstack Indigo
`#6366F1`, Electric Violet `#8B5CF6`, Neon Cyan `#06B6D4`, Cloud
White `#F8FAFC`, Slate `#64748B`; Space Grotesk / Inter / JetBrains
Mono), `spanstack-light`, `ocean`, `sunset`. Tokens resolve to CSS
custom properties — `colors.primary` → `--color-primary`,
`typography.heading` → `--font-heading`, `spacing.md` → `--space-md`,
`radius.md` → `--radius-md`, `shadows.md` → `--shadow-md` — with the
dark variant under `[data-theme="dark"]`. Custom themes can be saved
shared (`.spanstack/visual/themes.json`) and applied per project.

## Data binding and form events

- `bindings: {value: {endpoint: "/api/stats", jsonPath: "projects"}}`
  fetches JSON and renders the value at `jsonPath` into that prop.
- `bindings: {repeat: {endpoint: "/api/posts", jsonPath: "posts"}}`
  on a list repeats its first child per array item, substituting
  `{{field}}` placeholders.
- Form `events: {submit: {endpoint: "/api/auth/login", method:
  "POST"}}` (or the form's endpoint/method props) posts the fields as
  JSON. If the response contains `{"token": "..."}` it is stored in
  `localStorage["spanstack_token"]` and sent as a Bearer token on later
  form/binding requests.

## Code generation

```bash
spanstack visual generate my-site --target html --out site
spanstack visual generate my-site --target react --styling tailwind --out site-react
spanstack visual generate my-site --target vue --component-per-file --out site-vue
```

- **html:** one file per page (`index.html`, `login.html`, …),
  `styles.css` (theme variables, component classes, per-node classes,
  tablet/mobile media queries), `app.js` (forms, bindings, tabs,
  modals). Tailwind uses the Play CDN script; Bootstrap loads the
  Bootstrap 5 CDN stylesheet — both noted as warnings.
- **react:** `src/pages/<Page>.tsx` + `src/App.tsx` + `src/styles.css`;
  bindings become `useState`/`useEffect` fetches, repeats become
  `.map(...)`. **next:** app-router `app/<route>/page.tsx` +
  `app/layout.tsx` + `app/globals.css` (`"use client"`).
- **vue:** `src/pages/<Page>.vue` SFCs (`<script setup lang="ts">`,
  `ref`/`onMounted`, `v-for`). **nuxt:** `pages/<route>.vue` +
  `assets/css/main.css` (register it in `nuxt.config`).
- **angular:** `src/app/<page>/<page>.component.{ts,html,css}` —
  module/routing wiring is **not** generated (reported unsupported).
- **svelte:** `src/routes/<route>/+page.svelte` + `src/app.css`.

Every generation returns a report: `written`, `unchanged`,
`conflicts`, `unsupported` (features the target could not express,
e.g. interactive tabs/modal state, chart interactivity, unsupported
styling) and `warnings`.

### Manual-edit preservation

Generated files start with a marker comment carrying the sha256 of
the rest of the file (`spanstack:generated sha256=…`). Regeneration
refuses to overwrite a file whose content no longer matches its
marker — or that has no marker — and reports it as a conflict;
`--force` overwrites. Unchanged files are left alone.

## Storage and Studio API

`VisualService(workspace_root)` stores everything under
`.spanstack/visual/`: `projects/<id>.json`, `history/<id>/<version>.json`
(autosave snapshot on every save, named versions, restore, capped at
50), `assets/`, `components.json`, `themes.json`,
`generated/<id>/<target>/`. Project ids are sanitized, output
directories are confined to the workspace, zip import rejects
zip-slip paths, and asset uploads are validated by extension, size
(5 MiB) and magic bytes (SVG must not contain `<script>`). Export is
a zip of `project.json` + assets; import accepts JSON or zip and
never overwrites an existing project id.

Studio mounts the service at `/api/visual/*` behind the existing
per-launch token. Responses are plain JSON in the existing Studio
style (`{"project": …}`, `{"projects": […]}`, errors
`{"error": message}`):

| Route | Purpose |
| --- | --- |
| `GET /api/visual/components` | library + blocks + theme presets + shared components |
| `GET/POST /api/visual/projects` | list / create (`{name, template?, id?}`) |
| `GET/PUT/DELETE /api/visual/projects/{id}` | fetch / autosave / delete |
| `POST /api/visual/projects/{id}/pages` | add page (`{name, route?}`) |
| `PUT/DELETE /api/visual/projects/{id}/pages/{pageId}` | update / delete page |
| `POST /api/visual/projects/{id}/patch` | `{pageId, op}` node patch |
| `GET/POST /api/visual/projects/{id}/history` | list / named snapshot |
| `POST /api/visual/projects/{id}/history/{version}/restore` | restore |
| `POST /api/visual/projects/{id}/generate` | `{target, styling, outputDir?, force, componentPerFile}` → report |
| `GET /api/visual/projects/{id}/export` | zip download |
| `POST /api/visual/import` | JSON body, zip body, or multipart upload |
| `POST/GET /api/visual/assets`, `GET /api/visual/assets/{name}` | upload (multipart `file` or JSON `{filename, contentBase64}`) / list / serve |
| `GET/POST /api/visual/components/shared`, `DELETE …/shared/{id}` | shared custom components |
| `GET/POST /api/visual/themes`, `DELETE /api/visual/themes/{name}` | shared themes |
| `POST /api/visual/projects/{id}/theme` | apply preset name or theme object |

## CLI

```bash
spanstack visual new <name> [--template blank|landing]
spanstack visual list
spanstack visual generate <project> --target html|react|next|vue|nuxt|angular|svelte \
    --styling css|tailwind|bootstrap --out DIR [--force] [--component-per-file]
spanstack visual export <project> [--out file.zip]
spanstack visual import <project.json|file.zip>
spanstack visual serve <project> [--host 127.0.0.1] [--port 8080]
```

`--workspace DIR` selects the workspace (default: current directory).
`spanstack doctor` checks `spanstack_visual` (19 packages).

## Security

Document content is untrusted input to the generator: text and
attribute props are escaped per target, URLs pass a scheme allowlist
(http/https/mailto/tel, fragments, protocol-relative and relative
paths; `javascript:` and `data:text/html` become `#`), and style
values are sanitized (no `expression()`, `javascript:`, declaration
breakout). Injection through props is covered by tests for every
target. The service confines all paths to the workspace and the
Studio API requires the per-launch token like every other Studio
route.

## Example

`examples/visual-site/` — brand landing + login + dashboard project
with a custom component, form submit and data-bound stat/list, plus
committed `generated/` (HTML), `generated-react/` and
`generated-vue/` output.
