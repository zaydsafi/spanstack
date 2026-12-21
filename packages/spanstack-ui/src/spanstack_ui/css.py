"""Brand CSS for Spanstack UI: CSS variables, light/dark via ``data-theme``.

Brand palette: indigo #6366F1, violet #8B5CF6, cyan #06B6D4, navy #101426.
Type: Space Grotesk for headings, Inter for body text. No webfonts are
fetched (offline-friendly); if the host page loads those families the
stacks below pick them up, otherwise system fonts are used.
"""

from __future__ import annotations

BRAND = {
    "indigo": "#6366F1",
    "violet": "#8B5CF6",
    "cyan": "#06B6D4",
    "navy": "#101426",
}

_CSS = """\
:root {
  --ss-indigo: #6366F1;
  --ss-violet: #8B5CF6;
  --ss-cyan: #06B6D4;
  --ss-navy: #101426;
  --ss-gradient: linear-gradient(135deg, var(--ss-indigo), var(--ss-violet) 55%, var(--ss-cyan));
  --ss-bg: #f7f7fc;
  --ss-surface: #ffffff;
  --ss-surface-muted: #eeeef7;
  --ss-text: #17182b;
  --ss-muted: #5b5d78;
  --ss-border: #d9dae9;
  --ss-accent: var(--ss-indigo);
  --ss-accent-text: #ffffff;
  --ss-danger: #dc2626;
  --ss-danger-bg: #fef2f2;
  --ss-success: #15803d;
  --ss-success-bg: #f0fdf4;
  --ss-warning: #b45309;
  --ss-warning-bg: #fffbeb;
  --ss-info: #0369a1;
  --ss-info-bg: #f0f9ff;
  --ss-focus: var(--ss-cyan);
  --ss-radius: 0.75rem;
  --ss-radius-sm: 0.5rem;
  --ss-shadow: 0 1px 3px rgb(16 20 38 / 0.12), 0 8px 24px rgb(16 20 38 / 0.08);
  --ss-font-body: Inter, system-ui, -apple-system, "Segoe UI", sans-serif;
  --ss-font-heading: "Space Grotesk", Inter, system-ui, sans-serif;
  color-scheme: light;
}
[data-theme="dark"] {
  --ss-bg: var(--ss-navy);
  --ss-surface: #171b33;
  --ss-surface-muted: #1f2442;
  --ss-text: #f4f4fb;
  --ss-muted: #b9bbd6;
  --ss-border: #2e3357;
  --ss-danger-bg: #3a1522;
  --ss-success-bg: #0f2e1e;
  --ss-warning-bg: #37260d;
  --ss-info-bg: #0c2a3d;
  --ss-shadow: 0 1px 3px rgb(0 0 0 / 0.4), 0 8px 24px rgb(0 0 0 / 0.35);
  color-scheme: dark;
}
@media (prefers-color-scheme: dark) {
  :root:not([data-theme="light"]) {
    --ss-bg: var(--ss-navy);
    --ss-surface: #171b33;
    --ss-surface-muted: #1f2442;
    --ss-text: #f4f4fb;
    --ss-muted: #b9bbd6;
    --ss-border: #2e3357;
    --ss-danger-bg: #3a1522;
    --ss-success-bg: #0f2e1e;
    --ss-warning-bg: #37260d;
    --ss-info-bg: #0c2a3d;
    color-scheme: dark;
  }
}
body {
  margin: 0;
  background: var(--ss-bg);
  color: var(--ss-text);
  font-family: var(--ss-font-body);
  line-height: 1.55;
}
h1, h2, h3, h4 { font-family: var(--ss-font-heading); line-height: 1.2; }
a { color: var(--ss-accent); }
:focus-visible { outline: 3px solid var(--ss-focus); outline-offset: 2px; }
.ss-sr-only {
  position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px;
  overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; border: 0;
}
.ss-container { max-width: 72rem; margin: 0 auto; padding: 1.5rem 1rem 3rem; }
.ss-stack > * + * { margin-top: 1.25rem; }

/* Buttons */
.ss-btn {
  display: inline-flex; align-items: center; justify-content: center; gap: 0.5rem;
  font: inherit; font-weight: 600; text-decoration: none; cursor: pointer;
  padding: 0.625rem 1.25rem; border-radius: var(--ss-radius-sm);
  border: 1px solid transparent; background: var(--ss-surface-muted); color: var(--ss-text);
}
.ss-btn--primary { background: var(--ss-gradient); color: #fff; }
.ss-btn--secondary { background: var(--ss-surface); border-color: var(--ss-border); }
.ss-btn--ghost { background: transparent; color: var(--ss-accent); }
.ss-btn--danger { background: var(--ss-danger); color: #fff; }
.ss-btn--sm { padding: 0.375rem 0.875rem; font-size: 0.875rem; }
.ss-btn--lg { padding: 0.875rem 1.75rem; font-size: 1.0625rem; }
.ss-btn[disabled], .ss-btn[aria-disabled="true"] { opacity: 0.55; cursor: not-allowed; }

/* Forms */
.ss-field { margin-bottom: 1rem; }
.ss-label { display: block; font-weight: 600; margin-bottom: 0.375rem; }
.ss-required { color: var(--ss-danger); }
.ss-help { color: var(--ss-muted); font-size: 0.875rem; margin: 0.375rem 0 0; }
.ss-error { color: var(--ss-danger); font-size: 0.875rem; font-weight: 600; margin: 0.375rem 0 0; }
.ss-input, .ss-textarea, .ss-select {
  display: block; width: 100%; box-sizing: border-box; font: inherit;
  padding: 0.625rem 0.875rem; border-radius: var(--ss-radius-sm);
  border: 1px solid var(--ss-border); background: var(--ss-surface); color: var(--ss-text);
}
.ss-input[aria-invalid="true"], .ss-textarea[aria-invalid="true"],
.ss-select[aria-invalid="true"] { border-color: var(--ss-danger); }
.ss-checkbox { display: flex; align-items: flex-start; gap: 0.625rem; }
.ss-checkbox input {
  width: 1.125rem;
  height: 1.125rem;
  margin-top: 0.2rem;
  accent-color: var(--ss-indigo);
}
.ss-checkbox .ss-label { margin-bottom: 0; font-weight: 500; }

/* Cards, alerts, badges */
.ss-card {
  background: var(--ss-surface); border: 1px solid var(--ss-border);
  border-radius: var(--ss-radius); box-shadow: var(--ss-shadow); padding: 1.25rem;
}
.ss-card__title { margin: 0 0 0.5rem; font-size: 1.25rem; }
.ss-card__footer { margin-top: 1rem; padding-top: 1rem; border-top: 1px solid var(--ss-border); }
.ss-alert {
  display: flex; gap: 0.75rem; align-items: flex-start;
  border: 1px solid var(--ss-border); border-inline-start: 4px solid var(--ss-info);
  background: var(--ss-info-bg); border-radius: var(--ss-radius-sm); padding: 0.875rem 1rem;
}
.ss-alert--success {
  border-inline-start-color: var(--ss-success);
  background: var(--ss-success-bg);
}
.ss-alert--warning {
  border-inline-start-color: var(--ss-warning);
  background: var(--ss-warning-bg);
}
.ss-alert--danger { border-inline-start-color: var(--ss-danger); background: var(--ss-danger-bg); }
.ss-alert__title { font-weight: 700; }
.ss-alert__dismiss {
  margin-inline-start: auto; background: none; border: 0; font: inherit;
  font-size: 1.125rem; line-height: 1; cursor: pointer; color: inherit; padding: 0.25rem;
}
.ss-badge {
  display: inline-flex; align-items: center; gap: 0.375rem;
  font-size: 0.75rem; font-weight: 700; letter-spacing: 0.02em;
  padding: 0.1875rem 0.625rem; border-radius: 999px;
  background: var(--ss-surface-muted); color: var(--ss-text);
}
.ss-badge--primary { background: var(--ss-indigo); color: #fff; }
.ss-badge--accent { background: var(--ss-cyan); color: #062a33; }
.ss-badge--success { background: var(--ss-success); color: #fff; }
.ss-badge--warning { background: var(--ss-warning); color: #fff; }
.ss-badge--danger { background: var(--ss-danger); color: #fff; }

/* Tables */
.ss-table-wrap {
  overflow-x: auto;
  border: 1px solid var(--ss-border);
  border-radius: var(--ss-radius);
}
.ss-table { width: 100%; border-collapse: collapse; background: var(--ss-surface); }
.ss-table caption { text-align: start; font-weight: 700; padding: 0.875rem 1rem; }
.ss-table th, .ss-table td { padding: 0.75rem 1rem; text-align: start; }
.ss-table thead th {
  background: var(--ss-surface-muted); font-family: var(--ss-font-heading);
  border-bottom: 2px solid var(--ss-border);
}
.ss-table tbody tr + tr { border-top: 1px solid var(--ss-border); }
.ss-table--striped tbody tr:nth-child(even) { background: var(--ss-surface-muted); }

/* Navigation, breadcrumb, pagination, tabs */
.ss-nav {
  display: flex; align-items: center; gap: 1.5rem; flex-wrap: wrap;
  padding: 0.875rem 1rem; background: var(--ss-navy); color: #f4f4fb;
}
.ss-nav__brand {
  font-family: var(--ss-font-heading); font-weight: 700; font-size: 1.25rem;
  color: #fff; text-decoration: none; display: inline-flex; align-items: center; gap: 0.625rem;
}
.ss-nav__mark {
  width: 1.75rem; height: 1.75rem; border-radius: 0.5rem; background: var(--ss-gradient);
  display: inline-block;
}
.ss-nav__links {
  display: flex;
  gap: 0.5rem;
  flex-wrap: wrap;
  margin: 0;
  padding: 0;
  list-style: none;
}
.ss-nav__link {
  color: #d6d8f2;
  text-decoration: none;
  padding: 0.4375rem 0.875rem;
  border-radius: 999px;
}
.ss-nav__link:hover { color: #fff; background: rgb(255 255 255 / 0.12); }
.ss-nav__link[aria-current="page"] { color: #fff; background: var(--ss-indigo); }
.ss-breadcrumb ol {
  display: flex; flex-wrap: wrap; gap: 0.5rem; list-style: none; margin: 0; padding: 0;
  color: var(--ss-muted); font-size: 0.9375rem;
}
.ss-breadcrumb li + li::before { content: "/"; margin-inline-end: 0.5rem; color: var(--ss-muted); }
.ss-breadcrumb [aria-current="page"] { color: var(--ss-text); font-weight: 600; }
.ss-pagination ul {
  display: flex; flex-wrap: wrap; gap: 0.375rem; list-style: none; margin: 0; padding: 0;
}
.ss-pagination a, .ss-pagination span {
  display: inline-flex; min-width: 2.5rem; justify-content: center;
  padding: 0.5rem 0.75rem; border-radius: var(--ss-radius-sm);
  border: 1px solid var(--ss-border); background: var(--ss-surface);
  color: var(--ss-text); text-decoration: none;
}
.ss-pagination [aria-current="page"] {
  background: var(--ss-gradient);
  color: #fff;
  border-color: transparent;
}
.ss-pagination [aria-disabled="true"] { opacity: 0.5; }
.ss-tabs__list {
  display: flex; gap: 0.25rem; flex-wrap: wrap;
  border-bottom: 2px solid var(--ss-border);
}
.ss-tabs__tab {
  font: inherit; font-weight: 600; background: none; border: 0; cursor: pointer;
  padding: 0.625rem 1rem; color: var(--ss-muted);
  border-bottom: 3px solid transparent; margin-bottom: -2px;
}
.ss-tabs__tab[aria-selected="true"] {
  color: var(--ss-text);
  border-bottom-color: var(--ss-violet);
}
.ss-tabs__panel { padding: 1rem 0.25rem; }

/* Modal (native <dialog>) */
.ss-modal {
  border: 1px solid var(--ss-border); border-radius: var(--ss-radius);
  background: var(--ss-surface); color: var(--ss-text);
  box-shadow: var(--ss-shadow); padding: 0; max-width: min(32rem, calc(100vw - 2rem));
  width: 100%;
}
.ss-modal::backdrop { background: rgb(16 20 38 / 0.6); }
.ss-modal__header {
  display: flex; align-items: flex-start; gap: 1rem;
  padding: 1.25rem 1.25rem 0;
}
.ss-modal__title { margin: 0; font-size: 1.375rem; }
.ss-modal__close {
  margin-inline-start: auto; background: none; border: 0; font: inherit;
  font-size: 1.375rem; line-height: 1; cursor: pointer; color: var(--ss-muted); padding: 0.25rem;
}
.ss-modal__body { padding: 1rem 1.25rem; }
.ss-modal__footer {
  display: flex; justify-content: flex-end; gap: 0.75rem; flex-wrap: wrap;
  padding: 0 1.25rem 1.25rem;
}
@media (prefers-reduced-motion: reduce) {
  * { transition: none !important; animation: none !important; }
}
"""


def brand_css() -> str:
    """The full Spanstack UI stylesheet (variables + component classes)."""
    return _CSS


def style_tag() -> str:
    """``brand_css()`` wrapped in a ``<style>`` element for a page head."""
    return f"<style>\n{_CSS}</style>"
