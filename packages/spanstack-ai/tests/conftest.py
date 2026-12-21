import sys
from pathlib import Path

# spanstack-ai is wired into the root workspace; this path insert also keeps
# the src layout importable when running this package's tests standalone.
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import pytest  # noqa: E402
from ai_test_helpers import FAKE_KEY  # noqa: E402


@pytest.fixture
def fake_key():
    return FAKE_KEY
