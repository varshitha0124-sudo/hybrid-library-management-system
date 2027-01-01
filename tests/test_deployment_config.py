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


def test_database_url_normalizer_handles_render_copy_paste_wrappers():
    assert app_module._normalise_database_url(
        '"DATABASE_URL=postgres://user:password@host/db?sslmode=require"'
    ) == "postgresql://user:password@host/db?sslmode=require"


def test_render_uses_free_service_without_persistent_disk():
    render = Path("render.yaml").read_text(encoding="utf-8")
    assert "plan: free" in render
    assert "persistent-storage" not in render
    assert "sizeGB:" not in render
    assert 'LIBRARY_DEMO_MODE\n        value: "1"' in render


def test_due_date_backfill_is_not_sqlite_specific():
    source = Path("app.py").read_text(encoding="utf-8")
    assert "date(issue_date, '+21 days')" not in source
    assert "_backfill_missing_due_dates()" in source


def test_due_date_backfill_preserves_iso_dates():
    with app_module.app.app_context():
        book = app_module.Book(
            title="Backfill book", author="Author", total_copies=1, available_copies=1
        )
        student = app_module.Student(name="Backfill student", email="backfill@example.com")
        app_module.db.session.add_all([book, student])
        app_module.db.session.flush()
        transaction = app_module.Transaction(
            book_id=book.book_id,
            student_id=student.student_id,
            issue_date="2027-01-01",
            status="Issued",
        )
        app_module.db.session.add(transaction)
        app_module.db.session.commit()

        app_module._backfill_missing_due_dates()

        assert transaction.due_date == "2027-01-22"


def test_storage_configuration_ignores_whitespace_only_values(monkeypatch):
    monkeypatch.setenv("SUPABASE_URL", " ")
    monkeypatch.setenv("SUPABASE_SERVICE_ROLE_KEY", "service-role-key")
    monkeypatch.setenv("SUPABASE_STORAGE_BUCKET", "library-books")
    assert storage.configured() is False
