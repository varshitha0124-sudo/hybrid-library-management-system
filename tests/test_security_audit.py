import re

from app import Book, Student, Transaction, User, db


def csrf_token(client, path):
    response = client.get(path)
    assert response.status_code == 200
    return re.search(r'name="csrf_token" value="([^"]+)"', response.get_data(as_text=True)).group(1)


def seed_user(name, email, role, password="AdminPassword123!"):
    user = User(name=name, email=email, role=role, is_active=True)
    user.set_password(password)
    db.session.add(user)
    db.session.commit()
    return user


def test_malformed_session_id_is_rejected_without_server_error(client, app):
    with client.session_transaction() as session:
        session["_user_id"] = "not-an-integer"
    response = client.get("/dashboard")
    assert response.status_code == 302
    assert "/login" in response.headers["Location"]


def test_deactivated_user_is_removed_from_existing_session(client, app):
    user = seed_user("Deactivated Staff", "deactivated-session@example.com", "librarian")
    token = csrf_token(client, "/login")
    response = client.post("/login", data={
        "email": user.email, "password": "AdminPassword123!", "csrf_token": token,
    })
    assert response.status_code == 302
    user.is_active = False
    db.session.commit()
    assert client.get("/dashboard").status_code == 302


def test_unverified_student_cannot_login_or_be_issued_a_book(client, app):
    seed_user("Pending Student", "pending-audit@example.com", "student", "StudentPassword123!")
    student = Student(name="Pending Student", email="pending-audit@example.com", verification_status="Pending")
    db.session.add(student)
    db.session.commit()
    token = csrf_token(client, "/login")
    login_response = client.post("/login", data={
        "email": "pending-audit@example.com", "password": "StudentPassword123!", "csrf_token": token,
    })
    assert login_response.status_code == 200
    assert b"awaiting verification" in login_response.data


def test_librarian_cannot_issue_to_unverified_student(client, app):
    librarian = seed_user("Issue Audit", "issue-audit@example.com", "librarian")
    student = Student(name="Unverified Borrower", email="unverified-borrower@example.com", verification_status="Pending")
    book = Book(title="Issue Guard Book", author="Author", total_copies=1, available_copies=1)
    db.session.add_all([student, book])
    db.session.commit()
    token = csrf_token(client, "/login")
    client.post("/login", data={"email": librarian.email, "password": "AdminPassword123!", "csrf_token": token})
    token = csrf_token(client, "/issue-book")
    response = client.post("/issue-book", data={
        "csrf_token": token, "student_id": student.student_id, "book_id": book.book_id,
    }, follow_redirects=True)
    assert response.status_code == 200
    assert Transaction.query.filter_by(book_id=book.book_id).count() == 0


def test_role_boundaries_redirect_unauthorized_pages(client, app):
    student_user = seed_user("Boundary Student", "boundary-student@example.com", "student", "StudentPassword123!")
    db.session.add(Student(name=student_user.name, email=student_user.email, verification_status="Verified"))
    db.session.commit()
    token = csrf_token(client, "/login")
    client.post("/login", data={"email": student_user.email, "password": "StudentPassword123!", "csrf_token": token})
    assert client.get("/admin/users").status_code == 302
    assert client.get("/reports").status_code == 302
    assert client.get("/my-borrowings").status_code == 200


def test_invalid_email_is_rejected_by_account_validation(client, app):
    seed_user("Account Audit", "account-audit@example.com", "librarian")
    token = csrf_token(client, "/login")
    client.post("/login", data={"email": "account-audit@example.com", "password": "AdminPassword123!", "csrf_token": token})
    token = csrf_token(client, "/account")
    response = client.post("/account", data={
        "csrf_token": token, "name": "Account Audit", "email": "invalid-email",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert User.query.filter_by(email="invalid-email").count() == 0


def test_book_with_reading_history_cannot_be_deleted_as_orphan(client, app):
    librarian = seed_user("Delete Audit", "delete-audit@example.com", "librarian")
    book = Book(title="Protected History", author="Author", total_copies=1, available_copies=1)
    db.session.add(book)
    db.session.commit()
    from app import ReadingProgress
    db.session.add(ReadingProgress(book_id=book.book_id, student_id=1, progress_percent=20, updated_at="2026-12-30"))
    db.session.commit()
    token = csrf_token(client, "/login")
    client.post("/login", data={"email": librarian.email, "password": "AdminPassword123!", "csrf_token": token})
    token = csrf_token(client, "/books")
    response = client.post(f"/delete-book/{book.book_id}", data={"csrf_token": token}, follow_redirects=True)
    assert response.status_code == 200
    assert db.session.get(Book, book.book_id) is not None


def test_add_book_blocks_duplicate_title_and_author(client, app):
    librarian = seed_user("Duplicate Audit", "duplicate-audit@example.com", "librarian")
    db.session.add(Book(title="Duplicate Guard", author="Same Author", total_copies=1, available_copies=1))
    db.session.commit()
    before = Book.query.filter_by(title="Duplicate Guard").count()
    token = csrf_token(client, "/login")
    client.post("/login", data={"email": librarian.email, "password": "AdminPassword123!", "csrf_token": token})
    token = csrf_token(client, "/add-book")
    response = client.post("/add-book", data={
        "csrf_token": token, "title": "Duplicate Guard", "author": "Same Author", "copies": "3",
    }, follow_redirects=True)
    assert response.status_code == 200
    assert Book.query.filter_by(title="Duplicate Guard").count() == before


def test_login_is_throttled_after_repeated_failures(client, app):
    import app as app_module

    with app_module._LOGIN_FAILURES_LOCK:
        app_module._LOGIN_FAILURES.clear()
    for _ in range(app_module.LOGIN_FAILURE_LIMIT):
        token = csrf_token(client, "/login")
        response = client.post("/login", data={
            "email": "throttle-test@example.com", "password": "wrong-password",
            "csrf_token": token,
        })
        assert response.status_code == 200
    token = csrf_token(client, "/login")
    response = client.post("/login", data={
        "email": "throttle-test@example.com", "password": "wrong-password",
        "csrf_token": token,
    })
    assert response.status_code == 429
    with app_module._LOGIN_FAILURES_LOCK:
        app_module._LOGIN_FAILURES.clear()


def test_admin_role_can_manage_library_but_not_create_admins(client, app):
    admin = seed_user("Library Admin", "library-admin-role@example.com", "admin", "AdminPassword123!")
    token = csrf_token(client, "/login")
    assert client.post("/login", data={
        "email": admin.email, "password": "AdminPassword123!", "csrf_token": token,
    }).status_code == 302
    assert client.get("/admin/users").status_code == 200
    token = csrf_token(client, "/add-book")
    response = client.post("/add-book", data={
        "csrf_token": token, "title": "Admin Managed Book", "author": "Author", "copies": "1",
    })
    assert response.status_code == 302
    assert Book.query.filter_by(title="Admin Managed Book").count() == 1
    token = csrf_token(client, "/admin/users")
    response = client.post("/admin/users/create-admin", data={
        "csrf_token": token, "name": "Blocked Admin", "email": "blocked-admin@example.com",
        "initial_password": "InitialPassword123!",
    })
    assert response.status_code == 302
    assert User.query.filter_by(email="blocked-admin@example.com").count() == 0
