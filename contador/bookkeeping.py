"""Own immutable bookkeeping inputs and exact money, independent of client policy.

Amounts are Decimal inputs converted by coefficient arithmetic into integer minor
units. This pure boundary never changes decimal context or mutable account state.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

__all__ = ["BookkeepingError", "Book", "Account", "PostingLine", "PostingDraft"]

_Side = Literal["debit", "credit"]
_ErrorCode = Literal[
    "invalid_book",
    "invalid_account",
    "invalid_posting",
    "invalid_amount",
    "unknown_account",
    "foreign_account",
    "unbalanced_posting",
]


class BookkeepingError(ValueError):
    """Report a stable machine-readable validation code with a human explanation."""

    def __init__(self, code: _ErrorCode, message: str):
        self.code = code
        super().__init__(message)


def _require_uuid(value: UUID, code: _ErrorCode) -> None:
    if not isinstance(value, UUID):
        raise BookkeepingError(code, "Identity must be a UUID.")


def _require_text(value: str, code: _ErrorCode) -> None:
    if not isinstance(value, str) or not value.strip():
        raise BookkeepingError(code, "Text must be a nonblank string.")


def _require_exponent(value: int) -> None:
    if type(value) is not int or not 0 <= value <= 6:
        raise BookkeepingError(
            "invalid_book", "Minor-unit exponent must be 0 through 6."
        )


def _require_amount(amount: Decimal) -> None:
    if not isinstance(amount, Decimal) or not amount.is_finite():
        raise BookkeepingError("invalid_amount", "Amount must be a finite Decimal.")
    value = amount.as_tuple()
    if value.sign or not any(value.digits):
        raise BookkeepingError("invalid_amount", "Amount must be strictly positive.")


def _amount_minor(amount: Decimal, exponent: int) -> int:
    """Convert exact Decimal digits without rounding or ambient-context arithmetic."""
    _require_amount(amount)
    _require_exponent(exponent)
    value = amount.as_tuple()
    digits = value.digits
    shift = value.exponent + exponent
    if shift < 0:
        fractional_digits = -shift
        if fractional_digits >= len(digits) or any(digits[-fractional_digits:]):
            raise BookkeepingError(
                "invalid_amount", "Amount has precision beyond the book's minor unit."
            )
        digits = digits[:-fractional_digits]
        shift = 0
    coefficient = 0
    for digit in digits:
        coefficient = coefficient * 10 + digit
    return coefficient * 10**shift


@dataclass(frozen=True, slots=True)
class Book:
    """Declare caller-owned book identity and its single currency/precision policy."""

    book_id: UUID
    name: str
    currency: str = "USD"
    minor_unit_exponent: int = 2

    def __post_init__(self) -> None:
        _require_uuid(self.book_id, "invalid_book")
        _require_text(self.name, "invalid_book")
        if (
            not isinstance(self.currency, str)
            or len(self.currency) != 3
            or any(letter < "A" or letter > "Z" for letter in self.currency)
        ):
            raise BookkeepingError(
                "invalid_book", "Currency must be three uppercase ASCII letters."
            )
        _require_exponent(self.minor_unit_exponent)


@dataclass(frozen=True, slots=True)
class Account:
    """Identify an account within one book without storing entries or a balance."""

    account_id: UUID
    book_id: UUID
    name: str

    def __post_init__(self) -> None:
        _require_uuid(self.account_id, "invalid_account")
        _require_uuid(self.book_id, "invalid_account")
        _require_text(self.name, "invalid_account")


@dataclass(frozen=True, slots=True)
class PostingLine:
    """Describe a positive debit or credit before per-book amount normalization."""

    account_id: UUID
    side: _Side
    amount: Decimal

    def __post_init__(self) -> None:
        _require_uuid(self.account_id, "invalid_posting")
        if not isinstance(self.side, str) or self.side not in ("debit", "credit"):
            raise BookkeepingError("invalid_posting", "Side must be debit or credit.")
        _require_amount(self.amount)


@dataclass(frozen=True, slots=True)
class PostingDraft:
    """Preserve caller journal identity and ordered instructions without effects."""

    posting_id: UUID
    book_id: UUID
    effective_date: date
    description: str
    lines: tuple[PostingLine, ...]
    reference: str | None = None

    def __post_init__(self) -> None:
        _require_uuid(self.posting_id, "invalid_posting")
        _require_uuid(self.book_id, "invalid_posting")
        if type(self.effective_date) is not date:
            raise BookkeepingError("invalid_posting", "Effective date must be a date.")
        _require_text(self.description, "invalid_posting")
        if not isinstance(self.lines, tuple) or any(
            not isinstance(line, PostingLine) for line in self.lines
        ):
            raise BookkeepingError(
                "invalid_posting", "Lines must be a tuple of PostingLine."
            )
        if self.reference is not None and not isinstance(self.reference, str):
            raise BookkeepingError(
                "invalid_posting", "Reference must be a string or None."
            )
