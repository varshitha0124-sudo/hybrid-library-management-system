"""Create the current Hybrid Library schema for a new database.

Revision ID: 0001_initial_schema
Revises:
"""
from alembic import op
import sqlalchemy as sa


revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "users",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=150), nullable=False),
        sa.Column("email", sa.String(length=200), nullable=False),
        sa.Column("password_hash", sa.String(length=255), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column("is_active", sa.Boolean(), server_default=sa.true(), nullable=False),
        sa.PrimaryKeyConstraint("user_id"),
        sa.UniqueConstraint("email"),
    )
    op.create_table(
        "books",
        sa.Column("book_id", sa.Integer(), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("author", sa.String(length=200), nullable=False),
        sa.Column("total_copies", sa.Integer(), nullable=False),
        sa.Column("available_copies", sa.Integer(), nullable=False),
        sa.Column("isbn", sa.String(length=30)),
        sa.Column("publisher", sa.String(length=200)),
        sa.Column("publication_year", sa.String(length=10)),
        sa.Column("category", sa.String(length=100)),
        sa.Column("description", sa.Text()),
        sa.Column("cover_url", sa.String(length=500)),
        sa.Column("digital_filename", sa.String(length=255)),
        sa.Column("digital_original_name", sa.String(length=255)),
        sa.PrimaryKeyConstraint("book_id"),
    )
    op.create_table(
        "students",
        sa.Column("student_id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("email", sa.String(length=200)),
        sa.Column("verification_status", sa.String(length=20), server_default="Pending", nullable=False),
        sa.Column("external_id", sa.String(length=100)),
        sa.Column("verified_at", sa.String(length=25)),
        sa.PrimaryKeyConstraint("student_id"),
    )
    op.create_table(
        "transactions",
        sa.Column("transaction_id", sa.Integer(), nullable=False),
        sa.Column("book_id", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=False),
        sa.Column("issue_date", sa.String(), nullable=False),
        sa.Column("due_date", sa.String()),
        sa.Column("return_date", sa.String()),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("renewal_count", sa.Integer(), server_default="0", nullable=False),
        sa.ForeignKeyConstraint(["book_id"], ["books.book_id"]),
        sa.ForeignKeyConstraint(["student_id"], ["students.student_id"]),
        sa.PrimaryKeyConstraint("transaction_id"),
    )
    op.create_table(
        "fines",
        sa.Column("fine_id", sa.Integer(), nullable=False),
        sa.Column("transaction_id", sa.Integer(), nullable=False),
        sa.Column("amount", sa.Numeric(precision=10, scale=2), server_default="0", nullable=False),
        sa.Column("paid", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("created_at", sa.String(length=25), nullable=False),
        sa.ForeignKeyConstraint(["transaction_id"], ["transactions.transaction_id"]),
        sa.PrimaryKeyConstraint("fine_id"),
        sa.UniqueConstraint("transaction_id"),
    )
    op.create_table(
        "reservations",
        sa.Column("reservation_id", sa.Integer(), nullable=False),
        sa.Column("book_id", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=False),
        sa.Column("requested_at", sa.String(length=25), nullable=False),
        sa.Column("status", sa.String(length=20), server_default="Pending", nullable=False),
        sa.ForeignKeyConstraint(["book_id"], ["books.book_id"]),
        sa.ForeignKeyConstraint(["student_id"], ["students.student_id"]),
        sa.PrimaryKeyConstraint("reservation_id"),
    )
    op.create_table(
        "reading_progress",
        sa.Column("progress_id", sa.Integer(), nullable=False),
        sa.Column("book_id", sa.Integer(), nullable=False),
        sa.Column("student_id", sa.Integer(), nullable=False),
        sa.Column("progress_percent", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", sa.String(length=25), nullable=False),
        sa.ForeignKeyConstraint(["book_id"], ["books.book_id"]),
        sa.ForeignKeyConstraint(["student_id"], ["students.student_id"]),
        sa.PrimaryKeyConstraint("progress_id"),
    )
    op.create_table(
        "audit_logs",
        sa.Column("audit_id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer()),
        sa.Column("target_user_id", sa.Integer()),
        sa.Column("action", sa.String(length=100), nullable=False),
        sa.Column("details", sa.Text()),
        sa.Column("created_at", sa.String(length=25), nullable=False),
        sa.ForeignKeyConstraint(["actor_user_id"], ["users.user_id"]),
        sa.ForeignKeyConstraint(["target_user_id"], ["users.user_id"]),
        sa.PrimaryKeyConstraint("audit_id"),
    )


def downgrade():
    op.drop_table("audit_logs")
    op.drop_table("reading_progress")
    op.drop_table("reservations")
    op.drop_table("fines")
    op.drop_table("transactions")
    op.drop_table("students")
    op.drop_table("books")
    op.drop_table("users")
