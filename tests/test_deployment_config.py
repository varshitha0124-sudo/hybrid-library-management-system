from pathlib import Path
import json
import re
from urllib.error import URLError
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

import pytest

import app as app_module
from sqlalchemy.engine import make_url
from src import storage


def test_local_storage_and_sqlite_remain_defaults(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_STORAGE_BUCKET", raising=False)
    assert storage.configured() is False
    assert app_module.app.config["PRODUCTION_DATABASE"] is False
    assert app_module.app.config["SQLALCHEMY_DATABASE_URI"].startswith("sqlite:///")


def test_database_url_normalizer_handles_render_copy_paste_wrappers():
    normalized_url = app_module._normalise_database_url(
        '"DATABASE_URL=postgres://user:password@host/db?sslmode=require"'
    )
    assert normalized_url == "postgresql+psycopg2://user:password@host/db?sslmode=require"
    assert make_url(normalized_url).drivername == "postgresql+psycopg2"
    assert app_module._normalise_database_url(
        "postgresql://user:password@host/db"
    ) == "postgresql+psycopg2://user:password@host/db"
    assert app_module._normalise_database_url(
        "postgresql+psycopg://user:password@host/db"
    ) == "postgresql+psycopg2://user:password@host/db"


def test_postgresql_engine_options_enable_stale_connection_checks_and_ssl():
    options = app_module._database_engine_options("postgresql+psycopg2://user:pass@host/db")
    assert options["pool_pre_ping"] is True
    assert options["pool_recycle"] == 300
    assert options["pool_size"] == 5
    assert options["max_overflow"] == 2
    assert options["pool_timeout"] == 30
    assert options["connect_args"] == {"sslmode": "require"}
    explicit = app_module._database_engine_options(
        "postgresql+psycopg2://user:pass@host/db?sslmode=verify-full"
    )
    assert explicit["connect_args"]["sslmode"] == "verify-full"
    assert app_module._database_engine_options("sqlite:///local.db") == {}


def test_login_database_error_rolls_back_without_retry(client, app, monkeypatch):
    calls = {"execute": 0, "rollback": 0}

    def fail_execute(*args, **kwargs):
        calls["execute"] += 1
        raise OperationalError("SELECT", {}, RuntimeError("stale connection"))

    def rollback(_session):
        calls["rollback"] += 1

    monkeypatch.setattr(Session, "execute", fail_execute)
    monkeypatch.setattr(Session, "rollback", rollback)
    response = client.get("/login")
    token = re.search(r'name="csrf_token" value="([^"]+)"', response.get_data(as_text=True)).group(1)
    response = client.post("/login", data={
        "email": "db-outage@example.com", "password": "not-logged-or-retried", "csrf_token": token,
    })
    assert response.status_code == 503
    assert calls == {"execute": 1, "rollback": 1}


def test_postgresql_driver_dependency_is_present():
    requirements = Path("requirements.txt").read_text(encoding="utf-8").splitlines()
    assert any(requirement.lower().startswith("psycopg2-binary") for requirement in requirements)


def test_render_uses_free_service_without_persistent_disk():
    render = Path("render.yaml").read_text(encoding="utf-8")
    assert "plan: free" in render
    assert "persistent-storage" not in render
    assert "sizeGB:" not in render
    assert 'LIBRARY_DEMO_MODE\n        value: "1"' in render


def test_flask_migrate_configuration_and_reviewed_baseline_exist():
    migration_dir = Path("migrations")
    assert migration_dir.joinpath("env.py").is_file()
    assert migration_dir.joinpath("alembic.ini").is_file()
    baseline = migration_dir / "versions" / "0001_initial_schema.py"
    assert baseline.is_file()
    assert str(migration_dir.resolve()) == app_module.migrate.directory


def test_existing_local_sqlite_is_not_changed_during_startup(monkeypatch):
    def unexpected_create_all():
        raise AssertionError("existing local database must not be initialized automatically")

    monkeypatch.setattr(app_module.db, "create_all", unexpected_create_all)
    monkeypatch.setitem(app_module.app.config, "PRODUCTION_DATABASE", False)
    assert app_module._initialise_new_local_database() is False


def test_storage_configuration_ignores_whitespace_only_values(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", " ")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "library-books")
    assert storage.configured() is False


def test_complete_supabase_configuration_is_usable(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "library-books")
    assert storage.configuration_error() is None
    assert storage.configured() is True


@pytest.mark.parametrize("missing", storage.SUPABASE_CONFIG_KEYS)
def test_missing_supabase_configuration_is_reported_without_values(monkeypatch, missing):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "library-books")
    monkeypatch.delenv(missing, raising=False)
    error = storage.configuration_error()
    assert missing in error
    assert "test-service-role-key" not in error


def test_supabase_configuration_strips_whitespace_before_use(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "  https://project.supabase.co/  ")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "  test-service-role-key  ")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "  library-books  ")
    assert storage.configured() is True
    assert storage._object_url("books/example.pdf").startswith(
        "https://project.supabase.co/storage/v1/object/library-books/"
    )
    assert storage._headers()["Authorization"] == "Bearer test-service-role-key"


def test_invalid_supabase_url_is_rejected(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "not-a-url")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "library-books")
    assert "SUPABASE_URL" in storage.configuration_error()


def test_signed_url_sends_expiration_and_handles_storage_failure(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", "https://project.supabase.co")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "test-service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "library-books")
    observed = {}

    class Response:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return b'{"signedURL":"/object/sign/library-books/books/test.pdf?token=x"}'

    def fake_urlopen(request, timeout):
        observed["timeout"] = timeout
        observed["payload"] = json.loads(request.data.decode())
        return Response()

    monkeypatch.setattr(storage, "urlopen", fake_urlopen)
    signed = storage.signed_url("books/test.pdf", expires_in=120)
    assert signed.startswith("https://project.supabase.co/object/sign/")
    assert observed == {"timeout": 15, "payload": {"expiresIn": 120}}

    monkeypatch.setattr(storage, "urlopen", lambda *args, **kwargs: (_ for _ in ()).throw(URLError("offline")))
    with pytest.raises(storage.StorageError):
        storage.signed_url("books/test.pdf")


def test_production_startup_fails_before_database_access_when_storage_is_incomplete(monkeypatch):
    monkeypatch.delenv("SUPABASE_URL", raising=False)
    monkeypatch.delenv("SUPABASE_SERVICE_ROLE_KEY", raising=False)
    monkeypatch.delenv("SUPABASE_STORAGE_BUCKET", raising=False)
    with pytest.raises(RuntimeError, match="Production PostgreSQL requires valid Supabase Storage configuration"):
        app_module._validate_production_storage("postgresql+psycopg2://placeholder")
