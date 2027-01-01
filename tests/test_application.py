import io
import re
import zipfile
from datetime import date, timedelta
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError

from app import (
    DATA_DIR,
    Book,
    Fine,
    ReadingProgress,
    Reservation,
    Student,
    Transaction,
    User,
    AuditLog,
    _make_backup_archive,
    _overdue_amount,
    _validate_digital_file,
    db,
)


def csrf_token(client, path):
    response = client.get(path)
    assert response.status_code == 200
    token = re.search(r'name="csrf_token" value="([^"]+)"', response.get_data(as_text=True))
    assert token
    return token.group(1)


def login(client, email, password="AdminPassword123!"):
    if client.get("/dashboard").status_code == 200:
        token = csrf_token(client, "/account")
        client.post("/logout", data={"csrf_token": token}, follow_redirects=True)
    token = csrf_token(client, "/login")
    response = client.post("/login", data={"email": email, "password": password, "csrf_token": token})
    assert response.status_code == 302, response.get_data(as_text=True)


def seed_user(name, email, role, password="AdminPassword123!"):
    user = User(name=name, email=email, role=role, is_active=True)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


def seed_student(name="Test Student", email="student@example.com"):
    student = Student(name=name, email=email, verification_status="Verified")
    db.session.add(student)
    db.session.commit()
    return student


def test_first_time_super_admin_bootstrap_and_registration(client, app, monkeypatch):
    monkeypatch.setitem(app.config, "DEMO_MODE", True)
    monkeypatch.delenv("LIBRARY_ENABLE_SUPER_ADMIN_SETUP", raising=False)
    assert client.get("/setup/super-admin").status_code == 404
    monkeypatch.setenv("LIBRARY_ENABLE_SUPER_ADMIN_SETUP", "1")
    monkeypatch.delenv("SUPER_ADMIN_SETUP_TOKEN", raising=False)
    assert client.get("/setup/super-admin").status_code == 503
    monkeypatch.setenv("SUPER_ADMIN_SETUP_TOKEN", "test-setup-token")

    existing = User(name="Friend Student", email="friend-student-existing@example.com", role="student", is_active=True)
    existing.set_password("UnchangedStudentPassword123!")
    existing_profile = Student(name=existing.name, email=existing.email, verification_status="Verified")
    db.session.add_all([existing, existing_profile])
    db.session.commit()
    original_hash = existing.password_hash
    token = csrf_token(client, "/setup/super-admin")
    response = client.post("/setup/super-admin", data={
        "setup_token": "wrong-token", "name": "Blocked", "email": "blocked@example.test",
        "password": "AValidPassword123!", "csrf_token": token,
    })
    assert response.status_code == 403
    assert User.query.filter_by(role="super_admin").count() == 0
    token = csrf_token(client, "/setup/super-admin")
    response = client.post("/setup/super-admin", data={
        "setup_token": "test-setup-token", "name": "Attempted Overwrite",
        "email": existing.email, "password": "AnotherPassword123!", "csrf_token": token,
    })
    assert response.status_code == 409
    db.session.expire_all()
    unchanged = User.query.filter_by(email=existing.email).one()
    assert unchanged.role == "student" and unchanged.password_hash == original_hash

    monkeypatch.setitem(app.config, "WTF_CSRF_ENABLED", False)
    setup_client_a = app.test_client()
    setup_client_b = app.test_client()
    setup_payload_a = {
        "setup_token": "test-setup-token",
        "name": "First Admin",
        "email": "admin@example.com",
        "password": "AdminPassword123!",
    }
    setup_payload_b = dict(setup_payload_a)
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(
            lambda args: args[0].post("/setup/super-admin", data=args[1]),
            ((setup_client_a, setup_payload_a), (setup_client_b, setup_payload_b)),
        ))
    assert sorted(response.status_code for response in results) == [302, 404]
    admin = User.query.filter_by(email="admin@example.com").one()
    assert admin.role == "super_admin"
    assert admin.password_hash != "AdminPassword123!"
    assert admin.check_password("AdminPassword123!")
    unchanged = db.session.get(User, existing.user_id)
    assert unchanged.role == "student" and unchanged.is_active is True
    assert unchanged.password_hash == original_hash
    assert client.get("/setup/super-admin").status_code == 404
    login(client, "admin@example.com")
    assert client.get("/logout").status_code == 405
    token = csrf_token(client, "/account")
    assert client.post("/logout", data={"csrf_token": token}).status_code == 302
    assert client.get("/dashboard").status_code == 302

    student_client = app.test_client()
    login(student_client, existing.email, "UnchangedStudentPassword123!")
    assert student_client.get("/my-borrowings").status_code == 200

    token = csrf_token(client, "/register")
    response = client.post("/register", data={
        "name": "Pending Student",
        "email": "pending@example.com",
        "password": "StudentPassword123!",
        "csrf_token": token,
    })
    assert response.status_code == 302
    assert Student.query.filter_by(email="pending@example.com").one().verification_status == "Pending"


def test_csrf_and_role_protection(client, app):
    seed_user("Librarian", "librarian@example.com", "librarian")
    response = client.post("/add-book", data={"title": "Blocked", "author": "Nobody", "copies": "1"})
    assert response.status_code == 400
    login(client, "librarian@example.com")
    assert client.get("/reports").status_code == 200
    assert client.get("/setup/super-admin").status_code == 404


def test_book_crud_search_and_filters(client, app):
    seed_user("Librarian", "books-librarian@example.com", "librarian")
    login(client, "books-librarian@example.com")
    token = csrf_token(client, "/add-book")
    response = client.post("/add-book", data={
        "title": "Testing Flask",
        "author": "QA Author",
        "copies": "2",
        "csrf_token": token,
    })
    assert response.status_code == 302
    book = Book.query.filter_by(title="Testing Flask").one()
    assert client.get("/books?title=Testing").status_code == 200
    assert client.get("/books?author=QA").status_code == 200
    assert client.get("/books?category=Science").status_code == 200
    token = csrf_token(client, f"/edit-book/{book.book_id}")
    response = client.post(f"/edit-book/{book.book_id}", data={
        "title": "Testing Flask Updated", "author": "QA Author", "copies": "3",
        "category": "Programming", "csrf_token": token,
    })
    assert response.status_code == 302
    assert db.session.get(Book, book.book_id).total_copies == 3


def test_borrow_return_renew_reservation_and_fines(client, app):
    seed_user("Librarian", "loan-librarian@example.com", "librarian")
    seed_user("Student", "loan-student@example.com", "student", "StudentPassword123!")
    student = seed_student("Loan Student", "loan-student@example.com")
    book = Book(title="Loan Book", author="Author", total_copies=1, available_copies=1)
    reserved_book = Book(title="Reserved Book", author="Author", total_copies=1, available_copies=0)
    db.session.add_all([book, reserved_book])
    db.session.commit()

    login(client, "loan-librarian@example.com")
    token = csrf_token(client, "/issue-book")
    response = client.post("/issue-book", data={"student_id": student.student_id, "book_id": book.book_id, "csrf_token": token})
    assert response.status_code == 302
    loan = Transaction.query.filter_by(book_id=book.book_id, status="Issued").one()

    student_client = client
    login(student_client, "loan-student@example.com", "StudentPassword123!")
    for _ in range(2):
        token = csrf_token(student_client, "/my-borrowings")
        assert student_client.post(f"/renew-book/{loan.transaction_id}", data={"csrf_token": token}).status_code == 302
    token = csrf_token(student_client, "/account")
    response = student_client.post(f"/renew-book/{loan.transaction_id}", data={"csrf_token": token}, follow_redirects=True)
    assert b"renewal limit" in response.data

    loan.due_date = (date.today() - timedelta(days=5)).isoformat()
    db.session.commit()
    assert _overdue_amount(loan) == 6
    login(client, "loan-librarian@example.com")
    token = csrf_token(client, "/transactions")
    assert client.get("/fines").status_code == 200
    assert Fine.query.count() == 1
    token = csrf_token(client, "/transactions")
    assert client.post(f"/return-book/{loan.transaction_id}", data={"csrf_token": token}).status_code == 302
    assert db.session.get(Book, book.book_id).available_copies == 1

    login(student_client, "loan-student@example.com", "StudentPassword123!")
    token = csrf_token(student_client, "/books")
    response = student_client.post(f"/reserve-book/{reserved_book.book_id}", data={"csrf_token": token})
    assert response.status_code == 302
    assert Reservation.query.count() == 1


def test_inventory_updates_and_returns_are_idempotent(client, app):
    seed_user("Atomic Librarian", "atomic-librarian@example.com", "librarian")
    first_student = seed_student("Atomic Student One", "atomic-one@example.com")
    second_student = seed_student("Atomic Student Two", "atomic-two@example.com")
    book = Book(title="Atomic Copy", author="Author", total_copies=1, available_copies=1)
    db.session.add(book)
    db.session.commit()

    login(client, "atomic-librarian@example.com")
    token = csrf_token(client, "/issue-book")
    client.post("/issue-book", data={
        "student_id": first_student.student_id, "book_id": book.book_id,
        "csrf_token": token,
    })
    token = csrf_token(client, "/issue-book")
    client.post("/issue-book", data={
        "student_id": second_student.student_id, "book_id": book.book_id,
        "csrf_token": token,
    })

    db.session.expire_all()
    assert Book.query.filter_by(book_id=book.book_id).one().available_copies == 0
    assert Transaction.query.filter_by(book_id=book.book_id, status="Issued").count() == 1
    loan = Transaction.query.filter_by(book_id=book.book_id, status="Issued").one()
    token = csrf_token(client, "/issue-book")
    client.post(f"/return-book/{loan.transaction_id}", data={"csrf_token": token})
    token = csrf_token(client, "/issue-book")
    client.post(f"/return-book/{loan.transaction_id}", data={"csrf_token": token})

    db.session.expire_all()
    assert Book.query.filter_by(book_id=book.book_id).one().available_copies == 1
    assert Transaction.query.filter_by(book_id=book.book_id, status="Returned").count() == 1


def test_pending_reservation_duplicate_is_rejected(client, app):
    seed_user("Reservation Student User", "reservation-unique@example.com", "student", "StudentPassword123!")
    student = seed_student("Reservation Unique Student", "reservation-unique@example.com")
    book = Book(title="Unavailable Unique", author="Author", total_copies=1, available_copies=0)
    db.session.add(book)
    db.session.commit()
    login(client, "reservation-unique@example.com", "StudentPassword123!")

    for _ in range(2):
        token = csrf_token(client, "/books")
        client.post(f"/reserve-book/{book.book_id}", data={"csrf_token": token})

    assert Reservation.query.filter_by(
        book_id=book.book_id, student_id=student.student_id, status="Pending"
    ).count() == 1


def test_independent_sqlite_connections_serialize_inventory_and_state_changes(app):
    book = Book(title="Threaded Copy", author="Author", total_copies=1, available_copies=1)
    student = seed_student("Threaded Student", "threaded-student@example.com")
    db.session.add(book)
    db.session.commit()
    book_id = book.book_id
    student_id = student.student_id
    engine = db.engine

    def borrow_claim():
        with engine.begin() as connection:
            result = connection.execute(update(Book).where(
                Book.book_id == book_id, Book.available_copies > 0,
            ).values(available_copies=Book.available_copies - 1))
            return result.rowcount

    with ThreadPoolExecutor(max_workers=2) as pool:
        claims = list(pool.map(lambda _: borrow_claim(), range(2)))
    assert sum(claims) == 1

    loan = Transaction(book_id=book_id, student_id=student.student_id,
        issue_date=date.today().isoformat(), due_date=(date.today() + timedelta(days=21)).isoformat(),
        status="Issued", renewal_count=0)
    db.session.add(loan)
    db.session.commit()
    loan_id, old_due = loan.transaction_id, loan.due_date

    def return_claim():
        with engine.begin() as connection:
            changed = connection.execute(update(Transaction).where(
                Transaction.transaction_id == loan_id, Transaction.status == "Issued",
            ).values(status="Returned", return_date=date.today().isoformat()))
            if changed.rowcount != 1:
                return 0
            restored = connection.execute(update(Book).where(
                Book.book_id == book_id, Book.available_copies < Book.total_copies,
            ).values(available_copies=Book.available_copies + 1))
            return restored.rowcount

    with ThreadPoolExecutor(max_workers=2) as pool:
        returns = list(pool.map(lambda _: return_claim(), range(2)))
    assert sum(returns) == 1

    renewal_loan = Transaction(book_id=book_id, student_id=student.student_id,
        issue_date=date.today().isoformat(), due_date=old_due,
        status="Issued", renewal_count=0)
    db.session.add(renewal_loan)
    db.session.commit()
    renewal_id = renewal_loan.transaction_id
    renewed_due = (date.today() + timedelta(days=42)).isoformat()
    def renew_claim():
        with engine.begin() as connection:
            changed = connection.execute(update(Transaction).where(
                Transaction.transaction_id == renewal_id, Transaction.status == "Issued",
                Transaction.renewal_count == 0, Transaction.due_date == old_due,
            ).values(renewal_count=1, due_date=renewed_due))
            return changed.rowcount

    with ThreadPoolExecutor(max_workers=2) as pool:
        renewals = list(pool.map(lambda _: renew_claim(), range(2)))
    assert sum(renewals) == 1
    db.session.expire_all()
    assert db.session.get(Transaction, renewal_id).renewal_count == 1
    db.session.expire_all()
    assert db.session.get(Book, book_id).available_copies == 1
    assert db.session.get(Transaction, loan_id).status == "Returned"

    reserved_book = Book(title="Threaded Reservation", author="Author", total_copies=1, available_copies=0)
    db.session.add(reserved_book)
    db.session.commit()
    reserved_book_id = reserved_book.book_id

    def reservation_claim():
        try:
            with engine.begin() as connection:
                connection.execute(Reservation.__table__.insert().values(
                    book_id=reserved_book_id, student_id=student_id,
                    requested_at=date.today().isoformat(), status="Pending",
                ))
            return 1
        except IntegrityError:
            return 0

    with ThreadPoolExecutor(max_workers=2) as pool:
        reservations = list(pool.map(lambda _: reservation_claim(), range(2)))
    assert sum(reservations) == 1
    assert Reservation.query.filter_by(book_id=reserved_book_id, status="Pending").count() == 1


def test_digital_upload_download_and_progress(client, app, tmp_path):
    seed_user("Librarian", "digital-librarian@example.com", "librarian")
    seed_user("Student", "digital-student@example.com", "student", "StudentPassword123!")
    seed_student("Digital Student", "digital-student@example.com")
    book = Book(title="Digital Book", author="Author", total_copies=1, available_copies=1)
    db.session.add(book)
    db.session.commit()
    login(client, "digital-librarian@example.com")
    token = csrf_token(client, "/books")
    response = client.post(f"/upload-digital-book/{book.book_id}", data={
        "csrf_token": token,
        "digital_book": (io.BytesIO(b"%PDF-1.4\n%%EOF\n"), "book.pdf"),
    }, content_type="multipart/form-data")
    assert response.status_code == 302
    assert db.session.get(Book, book.book_id).digital_filename.endswith(".pdf")

    student_client = client
    login(student_client, "digital-student@example.com", "StudentPassword123!")
    assert student_client.get(f"/download-book/{book.book_id}").status_code == 200
    assert student_client.get(f"/read-book/{book.book_id}").status_code == 200
    token = csrf_token(student_client, f"/read-book/{book.book_id}")
    assert student_client.post(f"/reading-progress/{book.book_id}", data={"progress_percent": "45", "csrf_token": token}).status_code == 302
    assert ReadingProgress.query.filter_by(book_id=book.book_id).one().progress_percent == 45


def test_invalid_digital_file_is_rejected(client, app):
    seed_user("Librarian", "invalid-digital-librarian@example.com", "librarian")
    book = Book(title="Invalid Digital", author="Author", total_copies=1, available_copies=1)
    db.session.add(book)
    db.session.commit()
    login(client, "invalid-digital-librarian@example.com")
    token = csrf_token(client, "/books")
    response = client.post(f"/upload-digital-book/{book.book_id}", data={
        "csrf_token": token,
        "digital_book": (io.BytesIO(b"not a pdf"), "invalid.pdf"),
    }, content_type="multipart/form-data")
    assert response.status_code == 302
    assert db.session.get(Book, book.book_id).digital_filename is None


def test_supported_document_signatures(tmp_path):
    from zipfile import ZIP_DEFLATED

    valid = {
        "pdf": b"%PDF-1.7\ncontent",
        "doc": bytes.fromhex("D0CF11E0A1B11AE1") + b"doc-data",
        "txt": "Plain text ✓".encode("utf-8"),
    }
    archives = {
        "epub": {"mimetype": b"application/epub+zip", "META-INF/container.xml": b"<container/>"},
        "docx": {"[Content_Types].xml": b"<Types/>", "word/document.xml": b"<document/>"},
        "odt": {"mimetype": b"application/vnd.oasis.opendocument.text", "content.xml": b"<document/>"},
    }
    for extension, members in archives.items():
        path = tmp_path / f"valid.{extension}"
        with zipfile.ZipFile(path, "w", ZIP_DEFLATED) as archive:
            for name, data in members.items():
                archive.writestr(name, data)
        valid[extension] = path.read_bytes()
    for extension, data in valid.items():
        path = tmp_path / f"valid-check.{extension}"
        path.write_bytes(data)
        assert _validate_digital_file(path, extension)
    invalid = tmp_path / "invalid.doc"
    invalid.write_bytes(b"not a Word document")
    assert not _validate_digital_file(invalid, "doc")


def test_external_storage_upload_and_signed_download_are_mocked(client, app, monkeypatch):
    from src import storage

    librarian = seed_user("Mock Storage Librarian", "mock-storage-librarian@example.com", "librarian")
    seed_user("Mock Storage Student User", "mock-storage-student@example.com", "student", "StudentPassword123!")
    seed_student("Mock Storage Student", "mock-storage-student@example.com")
    book = Book(title="Mock Storage Book", author="Author", total_copies=1, available_copies=1)
    db.session.add(book)
    db.session.commit()
    uploaded = []
    signed = []
    monkeypatch.setattr(storage, "upload_file", lambda path, name, content_type: uploaded.append((name, content_type)))
    monkeypatch.setattr(storage, "signed_url", lambda name: signed.append(name) or "https://mock.example/signed")
    monkeypatch.setitem(app.config, "EXTERNAL_STORAGE", True)
    login(client, librarian.email)
    token = csrf_token(client, "/books")
    response = client.post(f"/upload-digital-book/{book.book_id}", data={
        "csrf_token": token, "digital_book": (io.BytesIO(b"%PDF-1.7\nmock"), "../safe.pdf"),
    }, content_type="multipart/form-data")
    assert response.status_code == 302
    db.session.expire_all()
    saved = db.session.get(Book, book.book_id)
    assert saved.digital_filename.endswith(".pdf") and "/" not in saved.digital_filename
    assert uploaded and uploaded[0][1] == "application/pdf"
    login(client, "mock-storage-student@example.com", "StudentPassword123!")
    assert client.get(f"/download-book/{book.book_id}").headers["Location"] == "https://mock.example/signed"
    assert signed == [f"books/{saved.digital_filename}"]


def test_super_admin_can_manage_librarians_safely(client, app):
    admin = seed_user("Account Admin", "account-admin@example.com", "super_admin")
    login(client, "account-admin@example.com")
    token = csrf_token(client, "/admin/users")
    response = client.post("/admin/users/create-librarian", data={
        "name": "Managed Librarian",
        "email": "managed-librarian@example.com",
        "initial_password": "InitialStaffPassword123!",
        "csrf_token": token,
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Temporary password:" not in response.data
    librarian = User.query.filter_by(email="managed-librarian@example.com").one()
    assert librarian.role == "librarian"
    assert librarian.check_password("InitialStaffPassword123!")
    assert AuditLog.query.filter_by(action="librarian_created", target_user_id=librarian.user_id).count() == 1

    token = csrf_token(client, "/admin/users")
    assert client.post(f"/admin/users/{librarian.user_id}/toggle", data={"csrf_token": token}).status_code == 302
    assert db.session.get(User, librarian.user_id).is_active is False
    token = csrf_token(client, "/admin/users")
    response = client.post(f"/admin/users/{librarian.user_id}/reset-password", data={
        "csrf_token": token, "new_password": "ReplacementPassword123!",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert b"Temporary password:" not in response.data
    db.session.expire_all()
    assert db.session.get(User, librarian.user_id).check_password("ReplacementPassword123!")
    assert AuditLog.query.filter_by(action="librarian_password_reset", target_user_id=librarian.user_id).count() == 1

    # The management surface never permits changing Super Admin status.
    token = csrf_token(client, "/admin/users")
    response = client.post(f"/admin/users/{admin.user_id}/toggle", data={"csrf_token": token}, follow_redirects=True)
    assert response.status_code == 200
    assert db.session.get(User, admin.user_id).is_active is True


def test_backup_archive_contains_database_and_uploads(client, app, tmp_path):
    seed_user("Admin", "backup-admin@example.com", "super_admin")
    upload_dir = Path(app.config["UPLOAD_FOLDER"]) / "books"
    upload_dir.mkdir(parents=True, exist_ok=True)
    (upload_dir / "test.txt").write_text("backup", encoding="utf-8")
    archive_path = tmp_path / "backup.zip"
    with app.app_context():
        _make_backup_archive(archive_path)
    with zipfile.ZipFile(archive_path) as archive:
        assert "library.db" in archive.namelist()
        assert "uploads/books/test.txt" in archive.namelist()

    login(client, "backup-admin@example.com")
    token = csrf_token(client, "/dashboard")
    with archive_path.open("rb") as backup_file:
        response = client.post("/restore", data={
            "csrf_token": token,
            "backup_file": (backup_file, "library-backup.zip"),
        }, content_type="multipart/form-data")
    assert response.status_code == 302


def test_restore_rejects_symlink_entries(client, app, tmp_path):
    seed_user("Symlink Backup Admin", "symlink-backup-admin@example.com", "super_admin")
    archive_path = tmp_path / "symlink-backup.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.write(DATA_DIR / "library.db", "library.db")
        link = zipfile.ZipInfo("uploads/escape")
        link.create_system = 3
        link.external_attr = (0o120777 << 16)
        archive.writestr(link, "../../outside.txt")
    login(client, "symlink-backup-admin@example.com")
    token = csrf_token(client, "/dashboard")
    with archive_path.open("rb") as backup_file:
        response = client.post("/restore", data={
            "csrf_token": token,
            "backup_file": (backup_file, "symlink-backup.zip"),
        }, content_type="multipart/form-data", follow_redirects=True)
    assert response.status_code == 200
    assert b"symbolic link" in response.data


def test_restore_rejects_corrupt_and_unexpected_archives(client, app, tmp_path):
    seed_user("Archive Validation Admin", "archive-validation@example.com", "super_admin")
    login(client, "archive-validation@example.com")
    for filename, members in (
        ("corrupt.zip", None),
        ("invalid-db.zip", {"library.db": b"not sqlite"}),
        ("unexpected.zip", {"library.db": (DATA_DIR / "library.db").read_bytes(), "secrets.txt": b"unexpected"}),
    ):
        path = tmp_path / filename
        if members is None:
            path.write_bytes(b"not a zip archive")
        else:
            with zipfile.ZipFile(path, "w") as archive:
                for name, data in members.items():
                    archive.writestr(name, data)
        token = csrf_token(client, "/dashboard")
        with path.open("rb") as backup_file:
            response = client.post("/restore", data={
                "csrf_token": token, "backup_file": (backup_file, filename),
            }, content_type="multipart/form-data", follow_redirects=True)
        assert response.status_code == 200
        assert b"Backup restore failed" in response.data
