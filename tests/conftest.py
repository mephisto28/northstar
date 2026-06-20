"""pytest configuration: temp data root + clean schema registry per test."""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Make src/ and project root importable without install (some tests touch apps/).
_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(_ROOT))
sys.path.insert(0, str(_ROOT / "src"))


@pytest.fixture()
def tmp_data_root(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    monkeypatch.setenv("NORTHSTAR_DATA_ROOT", str(tmp_path))
    return tmp_path


@pytest.fixture()
def fresh_registry():
    from northstar.data.schemas import global_registry

    reg = global_registry()
    reg.clear()
    yield reg
    reg.clear()
