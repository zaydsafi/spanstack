# Spanstack meta-package: installing `spanstack` pulls in the small
# core/http/routing/mvc/cli chain; `spanstack[full]` pulls in the whole
# 82-package ecosystem. The framework code lives in the spanstack_*
# packages (spanstack_core, spanstack_http, spanstack_routing,
# spanstack_mvc, spanstack_cli, ...); this package only carries the
# distribution metadata and version.
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("spanstack")
except PackageNotFoundError:  # running from a source tree, not installed
    __version__ = "0.24.0-alpha"

__all__ = ["__version__"]
