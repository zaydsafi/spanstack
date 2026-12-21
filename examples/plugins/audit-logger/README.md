# audit-logger

Sample plugin declaring the `database` permission. It records
`model.after_save` / `model.after_delete` events into an in-memory
trail (`plugin.ENTRIES`) and, only if the host grants `admin` and the
manifest declares it, adds an admin widget. Demonstrates capability
checks with `ctx.has(...)`.
