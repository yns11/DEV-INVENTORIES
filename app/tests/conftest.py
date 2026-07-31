import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))


@pytest.fixture(autouse=True)
def _local_db(tmp_path, monkeypatch):
    """Chaque test travaille sur une base SQLite jetable (schéma = Lakebase)."""
    monkeypatch.setenv("APP_LOCAL_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("PGHOST", raising=False)
    monkeypatch.setenv("APP_ENV", "local")

    from app.core import db as db_mod

    db_mod.reset_for_tests()
    db_mod.init_db()
    yield
    db_mod.reset_for_tests()


@pytest.fixture()
def client():
    from fastapi.testclient import TestClient

    from app.main import app

    with TestClient(app) as c:
        yield c
