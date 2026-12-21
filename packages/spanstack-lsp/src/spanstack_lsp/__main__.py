# `python -m spanstack_lsp`: run the LSP server on stdio.
from spanstack_lsp.server import main

if __name__ == "__main__":
    raise SystemExit(main())
