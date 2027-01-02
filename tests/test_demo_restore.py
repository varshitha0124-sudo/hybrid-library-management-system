from app import Book, Fine, ReadingProgress, Reservation, Student, Transaction, User, db
from src.demo_restore import preview_demo_restore, restore_demo_records


def test_recovered_demo_dataset_is_imported_idempotently_without_users(app):
    before = {
        "books": Book.query.count(), "students": Student.query.count(),
        "transactions": Transaction.query.count(), "fines": Fine.query.count(),
        "reservations": Reservation.query.count(), "reading_progress": ReadingProgress.query.count(),
        "users": User.query.count(),
    }
    owner = User(name="Existing Owner", email="owner-existing@example.com", role="super_admin", is_active=True)
    owner.set_password("ExistingOwnerPassword123!")
    db.session.add(owner)
    db.session.commit()
    original_hash = owner.password_hash

    plan = preview_demo_restore()
    assert plan["planned"] == {
        "books": 12, "students": 6, "transactions": 3, "fines": 2,
        "reservations": 1, "reading_progress": 2,
    }
    assert plan["digital_assets_not_uploaded"] == 8
    counts = restore_demo_records(db)
    db.session.commit()
    assert counts == plan["planned"]
    assert Book.query.count() == before["books"] + 12
    assert Student.query.count() == before["students"] + 6
    assert Transaction.query.count() == before["transactions"] + 3
    assert Fine.query.count() == before["fines"] + 2
    assert Reservation.query.count() == before["reservations"] + 1
    assert ReadingProgress.query.count() == before["reading_progress"] + 2
    assert User.query.count() == before["users"] + 1
    db.session.expire_all()
    preserved = User.query.filter_by(email=owner.email).one()
    assert preserved.role == "super_admin" and preserved.is_active is True
    assert preserved.password_hash == original_hash

    second_plan = preview_demo_restore()
    assert all(value == 0 for value in second_plan["planned"].values())
    assert all(value == 0 for value in restore_demo_records(db).values())
    db.session.commit()
    assert Book.query.count() == before["books"] + 12
    assert Student.query.count() == before["students"] + 6


def test_demo_restore_dashboard_route_is_super_admin_only(client, app):
    user = User(name="Restore Librarian", email="restore-librarian@example.com", role="librarian", is_active=True)
    user.set_password("RestoreStudentPassword123!")
    db.session.add(user)
    db.session.commit()
    token = client.get("/login")
    import re
    csrf = re.search(r'name="csrf_token" value="([^"]+)"', token.get_data(as_text=True)).group(1)
    assert client.post("/login", data={
        "email": user.email, "password": "RestoreStudentPassword123!", "csrf_token": csrf,
    }).status_code == 302
    assert client.get("/admin/demo-data").status_code == 302
