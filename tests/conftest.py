"""Pytest fixtures — import app with scheduler off."""

from __future__ import annotations

import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
os.chdir(ROOT)
os.environ.setdefault("SRM_SCHEDULER_ENABLED", "0")

import pytest

# Import after env
import app as srm_app  # noqa: E402


@pytest.fixture
def client():
    return srm_app.app.test_client()
