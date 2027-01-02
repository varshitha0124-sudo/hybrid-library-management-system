"""Idempotent import of the recovered, fictional demo catalogue dataset."""

import json
from pathlib import Path


DATA_PATH = Path(__file__).with_name("demo_restore_data.json")
RECORD_TABLES = ("books", "students", "transactions", "fines", "reservations", "reading_progress")


def load_dataset():
    with DATA_PATH.open(encoding="utf-8") as stream:
        return json.load(stream)


def _existing_book(record, Book):
    if record.get("isbn"):
        found = Book.query.filter_by(isbn=record["isbn"]).first()
        if found:
            return found
    return Book.query.filter(Book.title.ilike(record["title"]), Book.author.ilike(record["author"])).first()


def _existing_student(record, Student):
    if record.get("external_id"):
        found = Student.query.filter_by(external_id=record["external_id"]).first()
        if found:
            return found
    return Student.query.filter_by(email=record["email"]).first() if record.get("email") else None


def preview_demo_restore():
    from src.models import Book, Fine, ReadingProgress, Reservation, Student, Transaction

    data = load_dataset()
    existing_details = []
    new_books = set()
    for row in data["books"]:
        if _existing_book(row, Book) is None:
            new_books.add(row["source_id"])
        else:
            existing_details.append(f"Book: {row['title']} ({row.get('isbn') or row['author']})")
    new_students = set()
    for row in data["students"]:
        if _existing_student(row, Student) is None:
            new_students.add(row["source_id"])
        else:
            existing_details.append(f"Student profile: {row['email']}")
    new_transactions = {
        row["source_id"] for row in data["transactions"]
        if row["source_book_id"] in new_books and row["source_student_id"] in new_students
    }
    planned = {
        "books": len(new_books),
        "students": len(new_students),
        "transactions": len(new_transactions),
        "fines": sum(row["source_transaction_id"] in new_transactions for row in data["fines"]),
        "reservations": sum(row["source_book_id"] in new_books and row["source_student_id"] in new_students for row in data["reservations"]),
        "reading_progress": sum(row["source_book_id"] in new_books and row["source_student_id"] in new_students for row in data["reading_progress"]),
    }
    for row in data["transactions"]:
        if row["source_id"] not in new_transactions:
            existing_details.append(f"Loan: book source {row['source_book_id']} / student source {row['source_student_id']} / {row['issue_date']}")
    for row in data["fines"]:
        if row["source_transaction_id"] not in new_transactions:
            existing_details.append(f"Fine: source transaction {row['source_transaction_id']}")
    for row in data["reservations"]:
        if not (row["source_book_id"] in new_books and row["source_student_id"] in new_students):
            existing_details.append(f"Reservation: book source {row['source_book_id']} / student source {row['source_student_id']}")
    for row in data["reading_progress"]:
        if not (row["source_book_id"] in new_books and row["source_student_id"] in new_students):
            existing_details.append(f"Reading progress: book source {row['source_book_id']} / student source {row['source_student_id']}")
    totals = {table: len(data[table]) for table in RECORD_TABLES}
    return {
        "planned": planned,
        "skipped": {table: totals[table] - planned[table] for table in RECORD_TABLES},
        "digital_assets_not_uploaded": sum(bool(row.get("digital_filename")) and row["source_id"] in new_books for row in data["books"]),
        "original_totals": totals,
        "existing_details": existing_details,
    }


def restore_demo_records(db):
    """Add absent records only. Caller commits once or rolls back everything."""
    from src.models import Book, Fine, ReadingProgress, Reservation, Student, Transaction

    data = load_dataset()
    counts = {table: 0 for table in RECORD_TABLES}
    book_map, student_map, transaction_map = {}, {}, {}

    if db.engine.dialect.name == "postgresql":
        db.session.execute(db.text("SELECT pg_advisory_xact_lock(731942680115)"))

    for row in data["books"]:
        if _existing_book(row, Book):
            continue
        book = Book(
            title=row["title"], author=row["author"], isbn=row.get("isbn"),
            publisher=row.get("publisher"), publication_year=row.get("publication_year"),
            category=row.get("category"), description=row.get("description"),
            cover_url=row.get("cover_url"), total_copies=row["total_copies"],
            available_copies=row["available_copies"], digital_filename=None,
            digital_original_name=None,
        )
        db.session.add(book)
        db.session.flush()
        book_map[row["source_id"]] = book
        counts["books"] += 1

    for row in data["students"]:
        if _existing_student(row, Student):
            continue
        student = Student(
            name=row["name"], email=row.get("email"), external_id=row.get("external_id"),
            verification_status=row["verification_status"], verified_at=row.get("verified_at"),
        )
        db.session.add(student)
        db.session.flush()
        student_map[row["source_id"]] = student
        counts["students"] += 1

    for row in data["transactions"]:
        book = book_map.get(row["source_book_id"])
        student = student_map.get(row["source_student_id"])
        if not book or not student:
            continue
        transaction = Transaction(
            book_id=book.book_id, student_id=student.student_id,
            issue_date=row["issue_date"], due_date=row.get("due_date"),
            return_date=row.get("return_date"), status=row["status"],
            renewal_count=row.get("renewal_count", 0),
        )
        db.session.add(transaction)
        db.session.flush()
        transaction_map[row["source_id"]] = transaction
        counts["transactions"] += 1

    for row in data["fines"]:
        transaction = transaction_map.get(row["source_transaction_id"])
        if transaction:
            db.session.add(Fine(
                transaction_id=transaction.transaction_id, amount=row["amount"],
                paid=bool(row["paid"]), created_at=row["created_at"],
            ))
            counts["fines"] += 1

    for row in data["reservations"]:
        book = book_map.get(row["source_book_id"])
        student = student_map.get(row["source_student_id"])
        if book and student:
            db.session.add(Reservation(
                book_id=book.book_id, student_id=student.student_id,
                requested_at=row["requested_at"], status=row["status"],
            ))
            counts["reservations"] += 1

    for row in data["reading_progress"]:
        book = book_map.get(row["source_book_id"])
        student = student_map.get(row["source_student_id"])
        if book and student:
            db.session.add(ReadingProgress(
                book_id=book.book_id, student_id=student.student_id,
                progress_percent=row["progress_percent"], updated_at=row["updated_at"],
            ))
            counts["reading_progress"] += 1
    return counts
