from pathlib import Path

import app as app_module
from src import storage


def test_local_storage_and_sqlite_remain_defaults(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_STORAGE_BUCKET", raising=False)
    assert storage.configured() is False
    assert app_module.app.config["PRODUCTION_DATABASE"] is False
    assert app_module.app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:///")


def test_render_uses_free_service_without_persistent_disk():
    render = Path("render.yaml").read_text(encoding="utf-8")
    assert "plan: free" in render
    assert "persistent-storage" not in render
    assert "sizeGB:" not in render
    assert 'LIBRARY_DEMO_MODE\n        value: "1"' in render
