# Spanstack Visual Site (Milestone 8 example)

A visual-builder project and its generated code:

- `project.json` — the schemaVersion 1 document: brand landing page
  (navbar, hero, features, pricing, a custom `CtaBanner` component),
  a login page whose form posts to `/api/auth/login`, and a dashboard
  with a stat bound to `/api/stats` (`projects`) and a list repeating
  over `/api/posts` (`posts[].title` / `posts[].excerpt`).
- `generated/` — the runnable HTML site (`index.html`, `login.html`,
  `dashboard.html`, `styles.css`, `app.js`). **TESTED-RUNNABLE**: the
  test suite serves it and exercises the form/binding endpoints
  against a test API.
- `generated-react/` + `generated-vue/` — framework samples for
  inspection (component-per-file for `CtaBanner`).
  **COMPILE-CHECKED** 2026-12-21 (all six framework targets built +
  strict-typechecked in a hardening pass; browser runtime unverified).

Build Anything. Connect Everything.

## Try it

```bash
# Import into a workspace and serve the generated HTML site:
uv run spanstack visual import examples/visual-site/project.json
uv run spanstack visual serve visual-site            # http://127.0.0.1:8080/

# Or generate another target:
uv run spanstack visual generate visual-site --target react --out site-react
uv run spanstack visual generate visual-site --target html --styling tailwind --out site-tw
```

The login form and dashboard bindings call `/api/...` on the same
origin; without a backend they keep their static fallback content.
When the API returns `{"token": "..."}` from the login form, the
generated `app.js` stores it in `localStorage["spanstack_token"]` and
sends it as a Bearer token on later binding/form requests.

Generated files carry a `spanstack:generated` marker with a content
hash; regeneration refuses to overwrite manual edits unless
`--force` is passed.
