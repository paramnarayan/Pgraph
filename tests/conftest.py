import pytest


@pytest.fixture(autouse=True)
def fresh_database(tmp_path, monkeypatch):
    monkeypatch.setenv("CG_DB", str(tmp_path / "context.db"))
