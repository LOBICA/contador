"""Freeze schema version 1 for explicit replay in a caller-owned Alembic context.

Future schema changes belong in new helpers. These table definitions remain
stable so application revisions can replay their original migration contract.
"""

import sqlalchemy as sa
from alembic import op


def _define_tables(create_table):
    books = create_table(
        "contador_books",
        sa.Column("book_id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("currency", sa.String(3), nullable=False),
        sa.Column("minor_unit_exponent", sa.SmallInteger(), nullable=False),
        sa.CheckConstraint("btrim(name) <> ''", name="contador_books_name"),
        sa.CheckConstraint("currency ~ '^[A-Z]{3}$'", name="contador_books_currency"),
        sa.CheckConstraint(
            "minor_unit_exponent BETWEEN 0 AND 6", name="contador_books_exponent"
        ),
    )
    accounts = create_table(
        "contador_accounts",
        sa.Column(
            "book_id",
            sa.Uuid(),
            sa.ForeignKey("contador_books.book_id"),
            primary_key=True,
        ),
        sa.Column("account_id", sa.Uuid(), primary_key=True),
        sa.Column("name", sa.Text(), nullable=False),
        sa.CheckConstraint("btrim(name) <> ''", name="contador_accounts_name"),
    )
    postings = create_table(
        "contador_postings",
        sa.Column(
            "book_id",
            sa.Uuid(),
            sa.ForeignKey("contador_books.book_id"),
            primary_key=True,
        ),
        sa.Column("posting_id", sa.Uuid(), primary_key=True),
        sa.Column("effective_date", sa.Date(), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column("reference", sa.Text(), nullable=True),
        sa.Column("debit_total_minor", sa.Numeric(38, 0), nullable=False),
        sa.Column("credit_total_minor", sa.Numeric(38, 0), nullable=False),
        sa.CheckConstraint(
            "btrim(description) <> ''", name="contador_postings_description"
        ),
        sa.CheckConstraint(
            "debit_total_minor > 0 AND debit_total_minor = credit_total_minor",
            name="contador_postings_totals",
        ),
    )
    lines = create_table(
        "contador_lines",
        sa.Column("book_id", sa.Uuid(), primary_key=True),
        sa.Column("posting_id", sa.Uuid(), primary_key=True),
        sa.Column("line_no", sa.Integer(), primary_key=True),
        sa.Column("account_id", sa.Uuid(), nullable=False),
        sa.Column("side", sa.String(6), nullable=False),
        sa.Column("amount_minor", sa.Numeric(38, 0), nullable=False),
        sa.ForeignKeyConstraint(
            ["book_id", "posting_id"],
            ["contador_postings.book_id", "contador_postings.posting_id"],
        ),
        sa.ForeignKeyConstraint(
            ["book_id", "account_id"],
            ["contador_accounts.book_id", "contador_accounts.account_id"],
        ),
        sa.CheckConstraint("line_no >= 0", name="contador_lines_order"),
        sa.CheckConstraint("side IN ('debit', 'credit')", name="contador_lines_side"),
        sa.CheckConstraint("amount_minor > 0", name="contador_lines_positive"),
    )
    return books, accounts, postings, lines


metadata = sa.MetaData()
books, accounts, postings, lines = _define_tables(
    lambda name, *elements: sa.Table(name, metadata, *elements)
)


def upgrade() -> None:
    """Create contador tables through the active Alembic operation context."""
    _define_tables(op.create_table)


def downgrade() -> None:
    """Remove only schema-v1 tables for an explicit owner-controlled downgrade."""
    for name in (
        "contador_lines",
        "contador_postings",
        "contador_accounts",
        "contador_books",
    ):
        op.drop_table(name)
