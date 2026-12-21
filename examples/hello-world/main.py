# Spanstack hello-world example — now in MVC form.
#
#   Model:      app/models/__init__.py   (User dataclass + sample directory)
#   View:       app/views/*.spans        (layouts/app, home, user)
#   Controller: app/controllers/main.py  (HomeController, UserController)
#   Routes:     routes.py                (registered below)
#
# Run:  spanstack dev --app examples/hello-world/main.py:app
#   or: uv run spanstack dev --app main:app   (from this folder)
# Then: /home and /users/42/page (HTML), / , /users/42 and
#       /hello/world?lang=en (the original JSON endpoints, unchanged).
from __future__ import annotations

import sys
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

# The example package is named ``app`` (MVC convention) and its routes
# module is top-level ``routes``; if another project's ``app``/``routes``
# is already imported (e.g. in the full test suite, where examples/blog
# also has an ``app`` package), evict it so imports resolve to this
# example.  Same guard as examples/blog/main.py.
_existing_app = sys.modules.get("app")
if _existing_app is not None:
    _paths = [Path(p).resolve() for p in getattr(_existing_app, "__path__", [])]
    if BASE_DIR / "app" not in _paths:
        for _name in [n for n in sys.modules if n == "app" or n.startswith("app.")]:
            del sys.modules[_name]
_existing_routes = sys.modules.get("routes")
if _existing_routes is not None:
    _routes_file = getattr(_existing_routes, "__file__", None)
    if _routes_file is None or Path(_routes_file).resolve() != BASE_DIR / "routes.py":
        del sys.modules["routes"]

from routes import register as register_routes  # noqa: E402
from spanstack_core import Application  # noqa: E402
from spanstack_mvc import ViewEngine  # noqa: E402

app = Application("hello-world")
views = ViewEngine(BASE_DIR / "app" / "views")
app.set_views(views)
register_routes(app, views)
