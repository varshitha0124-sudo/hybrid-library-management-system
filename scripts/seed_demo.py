"""Create or refresh the isolated fictional demo environment.

This script deliberately sets demo-only storage paths before importing the
Flask application. It cannot open the real ``data/library.db`` unless the
source is manually changed.
"""

from __future__ import annotations

import os
import re
import secrets
import sys
import zipfile
from datetime import date
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DEMO_DATA_DIR = PROJECT_ROOT / "demo_data"
DEMO_UPLOAD_DIR = PROJECT_ROOT / "demo_uploads"
REAL_DATA_DIR = PROJECT_ROOT / "data"

if DEMO_DATA_DIR.resolve() == REAL_DATA_DIR.resolve():
    raise RuntimeError("Demo data directory must never be the real data directory")

sys.path.insert(0, str(PROJECT_ROOT))
from src.demo_seed_safety import configure_demo_seed_environment  # noqa: E402

configure_demo_seed_environment(os.environ, DEMO_DATA_DIR, DEMO_UPLOAD_DIR)
os.environ.setdefault("LIBRARY_SECRET_KEY", secrets.token_urlsafe(32))

from app import (  # noqa: E402
    Book,
    Fine,
    ReadingProgress,
    Reservation,
    Student,
    Transaction,
    User,
    app,
    db,
)


DEMO_PASSWORDS = {
    "demo-admin@example.com": "DemoAdmin!2026",
    "demo-librarian@example.com": "DemoLibrarian!2026",
    "demo.student@example.com": "DemoStudent!2026",
}


def upsert_user(name, email, role):
    user = User.query.filter_by(email=email).first()
    if user is None:
        user = User(email=email)
        db.session.add(user)
    user.name = name
    user.role = role
    user.is_active = True
    user.set_password(DEMO_PASSWORDS[email])
    return user


def upsert_student(name, email, external_id):
    student = Student.query.filter_by(email=email).first()
    if student is None:
        student = Student(email=email)
        db.session.add(student)
    student.name = name
    student.external_id = external_id
    student.verification_status = "Verified"
    student.verified_at = "2026-12-01"
    return student


def write_demo_document(filename, content):
    path = DEMO_UPLOAD_DIR / "books" / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    if filename.endswith(".epub"):
        with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr("mimetype", "application/epub+zip", compress_type=zipfile.ZIP_STORED)
            archive.writestr(
                "META-INF/container.xml",
                '<?xml version="1.0"?><container xmlns="urn:oasis:names:tc:opendocument:xmlns:container" version="1.0"><rootfiles><rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/></rootfiles></container>'
            )
            archive.writestr(
                "OEBPS/content.opf",
                '<?xml version="1.0"?><package xmlns="http://www.idpf.org/2007/opf" version="3.0"><manifest><item id="chapter" href="chapter.xhtml" media-type="application/xhtml+xml"/></manifest><spine><itemref idref="chapter"/></spine></package>'
            )
            archive.writestr("OEBPS/chapter.xhtml", f"<html><body><h1>Demo document</h1><p>{content}</p></body></html>")
    elif filename.endswith(".pdf"):
        path.write_bytes(_minimal_pdf(content))
    else:
        path.write_text(content, encoding="utf-8")
    return path.name


def _minimal_pdf(text):
    """Build a small standards-valid one-page PDF without external packages."""
    safe_text = " ".join(str(text).replace("(", "\\(").replace(")", "\\)").split())[:180]
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        f"BT /F1 16 Tf 72 720 Td ({safe_text}) Tj ET".encode("latin-1", errors="replace"),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for index, body in enumerate(objects, start=1):
        offsets.append(len(output))
        output.extend(f"{index} 0 obj\n".encode())
        if index == 4:
            output.extend(f"<< /Length {len(body)} >>\nstream\n".encode())
            output.extend(body)
            output.extend(b"\nendstream\n")
        else:
            output.extend(body + b"\n")
        output.extend(b"endobj\n")
    xref_offset = len(output)
    output.extend(f"xref\n0 {len(objects) + 1}\n".encode())
    output.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode())
    return bytes(output)


def upsert_book(data):
    book = Book.query.filter_by(title=data["title"]).first()
    if book is None:
        book = Book(title=data["title"], author=data["author"], total_copies=data["total_copies"], available_copies=data["available_copies"])
        db.session.add(book)
    for key, value in data.items():
        setattr(book, key, value)
    if data.get("digital_extension"):
        slug = re.sub(r"[^a-z0-9]+", "-", data["title"].lower()).strip("-")
        stored_name = f"demo-{slug}.{data['digital_extension']}"
        book.digital_filename = write_demo_document(stored_name, data["description"])
        book.digital_original_name = f"{data['title']}.{data['digital_extension']}"
    return book


def upsert_transaction(book, student, issue_date, due_date, return_date, status):
    transaction = Transaction.query.filter_by(
        book_id=book.book_id,
        student_id=student.student_id,
        issue_date=issue_date,
    ).first()
    if transaction is None:
        transaction = Transaction(book_id=book.book_id, student_id=student.student_id, issue_date=issue_date)
        db.session.add(transaction)
    transaction.due_date = due_date
    transaction.return_date = return_date
    transaction.status = status
    transaction.renewal_count = 0
    return transaction


def seed():
    DEMO_DATA_DIR.mkdir(parents=True, exist_ok=True)
    DEMO_UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

    with app.app_context():
        users = [
            upsert_user("Asha Demo", "demo-admin@example.com", "super_admin"),
            upsert_user("Rohan Demo", "demo-librarian@example.com", "librarian"),
            upsert_user("Mira Demo", "demo.student@example.com", "student"),
        ]
        students = [
            upsert_student("Mira Demo", "demo.student@example.com", "DEMO-STU-001"),
            upsert_student("Nila Kapoor", "nila.kapoor@example.com", "DEMO-STU-002"),
            upsert_student("Arjun Mehta", "arjun.mehta@example.com", "DEMO-STU-003"),
            upsert_student("Tara Bose", "tara.bose@example.com", "DEMO-STU-004"),
            upsert_student("Kabir Sen", "kabir.sen@example.com", "DEMO-STU-005"),
            upsert_student("Isha Roy", "isha.roy@example.com", "DEMO-STU-006"),
        ]
        books = [
            {"title": "The Clockwork Orchard", "author": "Leela Hart", "isbn": "9780000001001", "category": "Fiction", "total_copies": 3, "available_copies": 2, "description": "A fictional demo novel about an orchard of mechanical trees."},
            {"title": "Flask Field Notes", "author": "Devika Stone", "isbn": "9780000001002", "category": "Technology", "total_copies": 2, "available_copies": 1, "description": "A fictional guide to building small web systems.", "digital_extension": "pdf"},
            {"title": "Mango Season Algorithms", "author": "Kiran Vale", "isbn": "9780000001003", "category": "Technology", "total_copies": 0, "available_copies": 0, "description": "A fictional digital-only algorithms handbook.", "digital_extension": "epub"},
            {"title": "Rivers of Data", "author": "Anaya Brooks", "isbn": "9780000001004", "category": "Data", "total_copies": 2, "available_copies": 2, "description": "A fictional introduction to data literacy.", "digital_extension": "txt"},
            {"title": "Quiet Systems", "author": "Mohan Reed", "isbn": "9780000001005", "category": "Engineering", "total_copies": 4, "available_copies": 4, "description": "A fictional systems engineering title."},
            {"title": "The Paper Kite Atlas", "author": "Sana Wells", "isbn": "9780000001006", "category": "Travel", "total_copies": 2, "available_copies": 2, "description": "A fictional atlas for young explorers.", "digital_extension": "txt"},
            {"title": "Signals from Sundarban", "author": "Kabir Moss", "isbn": "9780000001007", "category": "Nature", "total_copies": 0, "available_copies": 0, "description": "A fictional field guide available digitally.", "digital_extension": "docx"},
            {"title": "Calculus of Rain", "author": "Rhea Cole", "isbn": "9780000001008", "category": "Science", "total_copies": 3, "available_copies": 3, "description": "A fictional science title."},
            {"title": "Garden of Small Robots", "author": "Om Das", "isbn": "9780000001009", "category": "Technology", "total_copies": 2, "available_copies": 2, "description": "A fictional robotics project book.", "digital_extension": "pdf"},
            {"title": "Languages of Lanterns", "author": "Maya Finch", "isbn": "9780000001010", "category": "Languages", "total_copies": 2, "available_copies": 2, "description": "A fictional language-learning book."},
            {"title": "Monsoon UX", "author": "Ira Bloom", "isbn": "9780000001011", "category": "Design", "total_copies": 1, "available_copies": 1, "description": "A fictional user-experience handbook.", "digital_extension": "odt"},
            {"title": "Coconut Grove Networks", "author": "Neel Harper", "isbn": "9780000001012", "category": "Networking", "total_copies": 0, "available_copies": 0, "description": "A fictional networking reference.", "digital_extension": "txt"},
        ]
        book_records = [upsert_book(book) for book in books]
        db.session.flush()

        overdue = upsert_transaction(book_records[0], students[1], "2026-11-01", "2026-11-22", None, "Issued")
        active = upsert_transaction(book_records[1], students[0], "2026-12-20", "2027-01-10", None, "Issued")
        returned = upsert_transaction(book_records[4], students[2], "2026-10-01", "2026-10-22", "2026-10-25", "Returned")
        db.session.flush()

        for transaction, amount, paid in ((overdue, 70, False), (returned, 4, True)):
            fine = Fine.query.filter_by(transaction_id=transaction.transaction_id).first()
            if fine is None:
                fine = Fine(transaction_id=transaction.transaction_id, created_at="2026-12-29")
                db.session.add(fine)
            fine.amount = amount
            fine.paid = paid

        reservation = Reservation.query.filter_by(book_id=book_records[0].book_id, student_id=students[3].student_id).first()
        if reservation is None:
            db.session.add(Reservation(book_id=book_records[0].book_id, student_id=students[3].student_id, requested_at="2026-12-28", status="Pending"))

        for book, student, percent in ((book_records[1], students[0], 42), (book_records[2], students[0], 75)):
            progress = ReadingProgress.query.filter_by(book_id=book.book_id, student_id=student.student_id).first()
            if progress is None:
                progress = ReadingProgress(book_id=book.book_id, student_id=student.student_id)
                db.session.add(progress)
            progress.progress_percent = percent
            progress.updated_at = "2026-12-29"

        db.session.execute(db.text("CREATE TABLE IF NOT EXISTS demo_seed_metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL)"))
        existing_seed = db.session.execute(
            db.text("SELECT key FROM demo_seed_metadata WHERE key = 'seed_version'")
        ).scalar()
        if existing_seed:
            db.session.execute(db.text(
                "UPDATE demo_seed_metadata SET value = '1' WHERE key = 'seed_version'"
            ))
        else:
            db.session.execute(db.text(
                "INSERT INTO demo_seed_metadata(key, value) VALUES ('seed_version', '1')"
            ))
        db.session.commit()
        print(f"Demo environment ready: {DEMO_DATA_DIR / 'library.db'}")
        print(f"Books={Book.query.count()} Students={Student.query.count()} Transactions={Transaction.query.count()} Fines={Fine.query.count()} Reservations={Reservation.query.count()} ReadingProgress={ReadingProgress.query.count()}")


if __name__ == "__main__":
    seed()
