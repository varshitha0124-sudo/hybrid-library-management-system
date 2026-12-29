import io
import re
import zipfile
from datetime import date, timedelta
from pathlib import Path

from app import (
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
    db,
)


def csrf_token(client, path):
    response = client.get(path)
    assert response.status_code == 200
    token = re.search(r'name="csrf_token" value="([^"]+)"', response.get_data(as_text=True))
    assert token
    return token.group(1)


def login(client, email, password="AdminPassword123!"):
    client.get("/logout", follow_redirects=True)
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


def test_first_time_super_admin_bootstrap_and_registration(client, app):
    token = csrf_token(client, "/setup/super-admin")
    response = client.post("/setup/super-admin", data={
        "setup_token": "test-setup-token",
        "name": "First Admin",
        "email": "admin@example.com",
        "password": "AdminPassword123!",
        "csrf_token": token,
    })
    assert response.status_code == 302
    admin = User.query.filter_by(email="admin@example.com").one()
    assert admin.role == "super_admin"
    assert admin.password_hash != "AdminPassword123!"
    assert admin.check_password("AdminPassword123!")
    login(client, "admin@example.com")
    assert client.get("/logout").status_code == 302
    assert client.get("/dashboard").status_code == 302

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


def test_super_admin_can_manage_librarians_safely(client, app):
    admin = seed_user("Account Admin", "account-admin@example.com", "super_admin")
    login(client, "account-admin@example.com")
    token = csrf_token(client, "/admin/users")
    response = client.post("/admin/users/create-librarian", data={
        "name": "Managed Librarian",
        "email": "managed-librarian@example.com",
        "csrf_token": token,
    }, follow_redirects=True)
    assert response.status_code == 200
    librarian = User.query.filter_by(email="managed-librarian@example.com").one()
    assert librarian.role == "librarian"
    assert AuditLog.query.filter_by(action="librarian_created", target_user_id=librarian.user_id).count() == 1

    token = csrf_token(client, "/admin/users")
    assert client.post(f"/admin/users/{librarian.user_id}/toggle", data={"csrf_token": token}).status_code == 302
    assert db.session.get(User, librarian.user_id).is_active is False
    token = csrf_token(client, "/admin/users")
    assert client.post(f"/admin/users/{librarian.user_id}/reset-password", data={"csrf_token": token}, follow_redirects=True).status_code == 200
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
