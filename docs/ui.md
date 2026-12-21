# UI kit (`spanstack-ui`, 0.16.0-alpha)

Accessible server-rendered HTML components for Spanstack. Stdlib-only;
every component returns an escaped-by-default HTML string (`SafeString`).

```python
from spanstack_ui import Button, Card, Input, Table, brand_css, showcase_page

page = f"<style>{brand_css()}</style>" + Card(
    [
        Input("email", label="Email", type="email", required=True, error="Email is invalid."),
        Button("Save", type="submit"),
    ],
    title="Profile",
)
demo = showcase_page(theme="dark")  # full HTML page using every component
```

- **Components**: `Button` (link or button, variants/sizes), `Input`,
  `Textarea`, `Select`, `Checkbox`, `Form` (CSRF hidden field), `Table`
  (caption, scope, dict or sequence rows), `Card`, `Modal` (native
  `<dialog>` + `modal_trigger`), `Alert`, `Badge`, `Pagination`
  (windowed, ellipsis), `Nav`, `Breadcrumb`, `Tabs` (ARIA pattern +
  `tabs_script()` keyboard support).
- **Accessibility**: labels wired with `for`/`id`, errors via
  `aria-invalid` + `aria-describedby` + `role="alert"`, `aria-current`
  on nav/breadcrumb/pagination, roving tabindex on tabs, visible
  `:focus-visible` rings, `prefers-reduced-motion` support.
- **Safety**: plain strings are HTML-escaped in text and attributes;
  nest components directly or use `mark_safe()` only for trusted markup.
- **Brand CSS**: `brand_css()` / `style_tag()` — indigo `#6366F1`,
  violet `#8B5CF6`, cyan `#06B6D4`, navy `#101426`, Space Grotesk
  headings / Inter body (font stacks only, nothing fetched), light theme
  by default, dark via `data-theme="dark"` or `prefers-color-scheme`.
- **Templates**: `template_helpers()` returns a name→callable dict to
  merge into a spanstack-templates context.

Limits: no client-side framework or hydration — interactivity is native
HTML (`<dialog>`, forms) plus the small tabs script; component CSS class
names are the styling contract (`ss-*`).
