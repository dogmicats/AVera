"""Shared pytest fixtures & factories for AVera tests.

Formalizes isolated AveraSettings / FastAPI TestClient creation so new tests
do not need to cross-import fixtures from other `test_*.py` modules.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from server.app import create_app
from server.config import AveraSettings


def make_isolated_settings(root: Path, **overrides: Any) -> AveraSettings:
    """Create fully isolated data/db/assets/plugins settings under `root`."""
    data_dir = root / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    defaults: dict[str, Any] = {
        "db_dir": data_dir / "db",
        "assets_dir": data_dir / "assets",
        "plugins_dir": data_dir / "plugins",
        "discovery_enabled": False,
        "trailers_enabled": False,
    }
    defaults.update(overrides)
    return AveraSettings(**defaults)


@pytest.fixture
def isolated_app(tmp_path: Path):
    """Yield `(TestClient, AppContext)` backed by a fresh temp database."""
    settings = make_isolated_settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        yield client, app.state.ctx
