from __future__ import annotations

import os
import tempfile

import pytest

# Point the service at a throwaway database before the app is imported.
_TMP = tempfile.mkdtemp(prefix="ops-tests-")
os.environ["OPS_DATA_DIR"] = _TMP
os.environ.pop("OPS_ACTION_WEBHOOK_URL", None)
os.environ.pop("OPS_API_KEY", None)


@pytest.fixture()
def fresh_engine(tmp_path, monkeypatch):
    """A clean engine and database for tests that count things."""
    from app.api import routes

    monkeypatch.setenv("OPS_DATA_DIR", str(tmp_path))
    routes.get_engine.cache_clear()
    engine = routes.get_engine()
    yield engine
    engine.store.close()
    routes.get_engine.cache_clear()
