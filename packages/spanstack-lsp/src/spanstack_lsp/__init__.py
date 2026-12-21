"""Spanstack language server (Milestone 7): LSP over stdio.

Reuses the editor services from spanstack-studio (lsp -> studio is the
dependency direction; studio never imports the LSP package).
Run with ``spanstack lsp`` or ``python -m spanstack_lsp``.
"""

from spanstack_lsp.server import LspServer, __version__, main, run_stdio

__all__ = ["LspServer", "__version__", "main", "run_stdio"]
