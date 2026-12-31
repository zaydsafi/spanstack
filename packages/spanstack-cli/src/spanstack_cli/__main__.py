"""`python -m spanstack_cli` — same entry as the `spanstack` script.

The desktop Studio shell uses this when the console script is not on
PATH (common on Windows GUI launches).
"""

from spanstack_cli.main import main

if __name__ == "__main__":
    raise SystemExit(main())
