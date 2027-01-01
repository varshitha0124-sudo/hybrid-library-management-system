"""Protect active loans and pending reservations from duplicates.

Revision ID: 0002_concurrent_loan_integrity
Revises: 0001_initial_schema
"""
from alembic import op
import sqlalchemy as sa


revision = "0002_concurrent_loan_integrity"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade():
    op.create_index(
        "uq_transactions_active_student_book",
        "transactions",
        ["student_id", "book_id"],
        unique=True,
        sqlite_where=sa.text("status = 'Issued'"),
        postgresql_where=sa.text("status = 'Issued'"),
    )
    op.create_index(
        "uq_reservations_pending_student_book",
        "reservations",
        ["student_id", "book_id"],
        unique=True,
        sqlite_where=sa.text("status = 'Pending'"),
        postgresql_where=sa.text("status = 'Pending'"),
    )


def downgrade():
    op.drop_index("uq_reservations_pending_student_book", table_name="reservations")
    op.drop_index("uq_transactions_active_student_book", table_name="transactions")
