from sqlalchemy import Index, text
from src.extensions import db

class Book(db.Model):
    __tablename__ = "books"

    book_id = db.Column(db.Integer, primary_key=True)
    title = db.Column(db.String(200), nullable=False)
    author = db.Column(db.String(200), nullable=False)
    total_copies = db.Column(db.Integer, nullable=False)
    available_copies = db.Column(db.Integer, nullable=False)

    # Additional book information
    isbn = db.Column(db.String(30))
    publisher = db.Column(db.String(200))
    publication_year = db.Column(db.String(10))
    category = db.Column(db.String(100))
    description = db.Column(db.Text)
    cover_url = db.Column(db.String(500))
    digital_filename = db.Column(db.String(255))
    digital_original_name = db.Column(db.String(255))

class Student(db.Model):
    __tablename__ = "students"

    student_id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(200), nullable=False)
    email = db.Column(db.String(200))
    verification_status = db.Column(db.String(20), nullable=False, default="Pending")
    external_id = db.Column(db.String(100))
    verified_at = db.Column(db.String(25))

class Transaction(db.Model):
    __tablename__ = "transactions"

    transaction_id = db.Column(db.Integer, primary_key=True)

    book_id = db.Column(
        db.Integer,
        db.ForeignKey("books.book_id"),
        nullable=False
    )

    student_id = db.Column(
        db.Integer,
        db.ForeignKey("students.student_id"),
        nullable=False
    )

    issue_date = db.Column(db.String, nullable=False)
    due_date = db.Column(db.String)
    return_date = db.Column(db.String)
    status = db.Column(db.String, nullable=False)
    renewal_count = db.Column(db.Integer, nullable=False, default=0)

    __table_args__ = (
        Index(
            "uq_transactions_active_student_book",
            "student_id", "book_id", unique=True,
            sqlite_where=text("status = 'Issued'"),
            postgresql_where=text("status = 'Issued'"),
        ),
    )

    book = db.relationship("Book", backref="transactions")
    student = db.relationship("Student", backref="transactions")


class Fine(db.Model):
    __tablename__ = "fines"

    fine_id = db.Column(db.Integer, primary_key=True)
    transaction_id = db.Column(
        db.Integer,
        db.ForeignKey("transactions.transaction_id"),
        nullable=False,
        unique=True
    )
    amount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    paid = db.Column(db.Boolean, nullable=False, default=False)
    created_at = db.Column(db.String(25), nullable=False)

    transaction = db.relationship("Transaction", backref=db.backref("fine", uselist=False))


class Reservation(db.Model):
    __tablename__ = "reservations"

    reservation_id = db.Column(db.Integer, primary_key=True)
    book_id = db.Column(db.Integer, db.ForeignKey("books.book_id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.student_id"), nullable=False)
    requested_at = db.Column(db.String(25), nullable=False)
    status = db.Column(db.String(20), nullable=False, default="Pending")

    __table_args__ = (
        Index(
            "uq_reservations_pending_student_book",
            "student_id", "book_id", unique=True,
            sqlite_where=text("status = 'Pending'"),
            postgresql_where=text("status = 'Pending'"),
        ),
    )

    book = db.relationship("Book", backref="reservations")
    student = db.relationship("Student", backref="reservations")


class ReadingProgress(db.Model):
    __tablename__ = "reading_progress"

    progress_id = db.Column(db.Integer, primary_key=True)
    book_id = db.Column(db.Integer, db.ForeignKey("books.book_id"), nullable=False)
    student_id = db.Column(db.Integer, db.ForeignKey("students.student_id"), nullable=False)
    progress_percent = db.Column(db.Integer, nullable=False, default=0)
    updated_at = db.Column(db.String(25), nullable=False)

    book = db.relationship("Book")
    student = db.relationship("Student")


class AuditLog(db.Model):
    """Security-relevant account-management events."""

    __tablename__ = "audit_logs"

    audit_id = db.Column(db.Integer, primary_key=True)
    actor_user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    target_user_id = db.Column(db.Integer, db.ForeignKey("users.user_id"))
    action = db.Column(db.String(100), nullable=False)
    details = db.Column(db.Text)
    created_at = db.Column(db.String(25), nullable=False)

    actor = db.relationship("User", foreign_keys=[actor_user_id])
    target = db.relationship("User", foreign_keys=[target_user_id])
