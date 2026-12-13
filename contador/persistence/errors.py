"""Expose adapter errors while preserving the core validation exception family."""

from typing import Literal

from contador.bookkeeping import BookkeepingError

_PersistenceCode = Literal[
    "invalid_transaction",
    "not_found",
    "definition_conflict",
    "idempotency_conflict",
    "storage_limit",
    "invalid_query",
    "invalid_link",
    "already_reversed",
]


class PersistenceError(BookkeepingError):
    """Report a stable persistence code without owning caller recovery/rollback."""

    def __init__(self, code: _PersistenceCode, message: str):
        self.code = code
        ValueError.__init__(self, message)
