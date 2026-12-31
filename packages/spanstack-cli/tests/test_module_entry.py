"""`python -m spanstack_cli` entry (desktop Studio fallback launch)."""

import subprocess
import sys


def test_python_m_spanstack_cli_version() -> None:
    result = subprocess.run(
        [sys.executable, "-m", "spanstack_cli", "--version"],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert result.returncode == 0, result.stderr
    assert "spanstack" in result.stdout.lower()
