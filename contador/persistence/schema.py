"""Expose current SQLAlchemy table metadata without creating database resources."""

from contador.persistence.migrations.v1 import (
    accounts,
    books,
    lines,
    metadata,
    postings,
)

__all__ = ["metadata", "books", "accounts", "postings", "lines"]
