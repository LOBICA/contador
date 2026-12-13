"""Expose current SQLAlchemy table metadata without creating database resources."""

import sqlalchemy as sa

from contador.persistence.migrations import v1, v2

metadata = sa.MetaData()
for table in v1.metadata.sorted_tables:
    table.to_metadata(metadata)
books = metadata.tables["contador_books"]
accounts = metadata.tables["contador_accounts"]
postings = metadata.tables["contador_postings"]
lines = metadata.tables["contador_lines"]
v2._extend_metadata(postings, lines)

__all__ = ["metadata", "books", "accounts", "postings", "lines"]
