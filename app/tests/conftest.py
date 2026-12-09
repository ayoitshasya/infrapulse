"""Shared test setup.

LOG_FILE must be set *before* main is imported, because logging is
configured at import time. Pointing it at a temp dir keeps test runs
from writing into the repo.
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

LOG_PATH = Path(tempfile.mkdtemp()) / "test-app.log"
os.environ["LOG_FILE"] = str(LOG_PATH)

# Make `import main` work no matter which directory pytest is run from.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

import main  # noqa: E402


@pytest.fixture
def client() -> TestClient:
    return TestClient(main.app)


@pytest.fixture
def log_path() -> Path:
    return LOG_PATH
