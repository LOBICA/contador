"""Own immutable ledger read results and filter-bound cursor positions."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Literal
from uuid import UUID

from contador.bookkeeping import ValidatedPosting

PostingKind = Literal["standard", "opening", "adjustment", "reversal"]


@dataclass(frozen=True, slots=True)
class StoredPosting:
    """Expose validated financial instructions with stored provenance metadata."""

    posting: ValidatedPosting
    kind: PostingKind
    related_posting_id: UUID | None
    recorded_at: datetime | None


@dataclass(frozen=True, slots=True)
class AccountBalance:
    """Report exact debit-positive totals at an inclusive effective-date cutoff."""

    book_id: UUID
    account_id: UUID
    currency: str
    minor_unit_exponent: int
    debit_total_minor: int
    credit_total_minor: int
    balance_minor: int
    as_of: date | None


@dataclass(frozen=True, slots=True)
class LedgerCursor:
    """Bind a last-row keyset position to its original book/account/date filters."""

    book_id: UUID
    effective_date: date
    posting_id: UUID
    line_no: int
    account_id: UUID | None = None
    from_date: date | None = None
    through_date: date | None = None


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """Expose one immutable financial line and its posting's traceability fields."""

    book_id: UUID
    posting_id: UUID
    account_id: UUID
    line_no: int
    effective_date: date
    side: Literal["debit", "credit"]
    amount_minor: int
    delta_minor: int
    description: str
    reference: str | None
    kind: PostingKind
    related_posting_id: UUID | None
    recorded_at: datetime | None


@dataclass(frozen=True, slots=True)
class LedgerPage:
    """Return a bounded ordered tuple and its next filter-bound cursor, if any."""

    items: tuple[LedgerEntry, ...]
    next_cursor: LedgerCursor | None
