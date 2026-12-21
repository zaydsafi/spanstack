"""Audit Logger sample plugin.

Model-event hooks require the declared+granted ``database`` capability
and the admin widget requires ``admin`` — this plugin declares only
``database``, so it registers the widget only when the host also grants
``admin`` *and* the manifest is extended; by default the widget is
skipped (see ``ctx.has``).  Entries are kept in ``ENTRIES`` for hosts
and tests to inspect; a real plugin would persist them.
"""

ENTRIES = []


def register(ctx):
    def record(action):
        def handler(model=None, instance=None, **kwargs):
            entry = {"action": action, "model": model, "instance": repr(instance)}
            ENTRIES.append(entry)
            del ENTRIES[: max(0, len(ENTRIES) - int(ctx.settings.get("max_entries", 100)))]
            return entry

        return handler

    ctx.on("model.after_save", record("save"))
    ctx.on("model.after_delete", record("delete"))
    if ctx.has("admin"):
        ctx.on("admin.widgets", lambda: {"title": "Audit trail", "entries": len(ENTRIES)})
