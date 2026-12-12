import sys
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "vw-plugin" / "vwmcp"))


@pytest.fixture
def fake_vs():
    """A stand-in for Vectorworks' built-in `vs` module."""
    vs = types.ModuleType("vs")
    vs.GetFName = lambda: "Plot.vwx"
    vs.calls = []
    return vs


@pytest.fixture
def root(tmp_path):
    return tmp_path / "vwmcp"


@pytest.fixture(autouse=True)
def error_output_file(tmp_path, monkeypatch):
    """Keep the client's Script Errors check off the user's real Error Output
    file: every test gets its own (absent until written)."""
    from vwmcp import screenshot

    path = tmp_path / "VW Error Output"
    monkeypatch.setattr(screenshot, "error_output_path", lambda app: path)
    return path
