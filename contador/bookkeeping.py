"""Own immutable bookkeeping inputs and exact money, independent of client policy.

Amounts are Decimal inputs converted by coefficient arithmetic into integer minor
units. This pure boundary never changes decimal context or mutable account state.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Literal
from uuid import UUID

__all__ = [
    "BookkeepingError",
    "Book",
    "Account",
    "PostingLine",
    "PostingDraft",
    "ValidatedLine",
    "ValidatedPosting",
    "validate_posting",
    "account_deltas",
]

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


def _require_currency(value: str) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 3
        or any(letter < "A" or letter > "Z" for letter in value)
    ):
        raise BookkeepingError(
            "invalid_book", "Currency must be three uppercase ASCII letters."
        )


def _require_posting_metadata(
    posting_id, book_id, effective_date, description, reference
):
    _require_uuid(posting_id, "invalid_posting")
    _require_uuid(book_id, "invalid_posting")
    if type(effective_date) is not date:
        raise BookkeepingError("invalid_posting", "Effective date must be a date.")
    _require_text(description, "invalid_posting")
    if reference is not None and not isinstance(reference, str):
        raise BookkeepingError("invalid_posting", "Reference must be a string or None.")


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
        _require_currency(self.currency)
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
        _require_posting_metadata(
            self.posting_id,
            self.book_id,
            self.effective_date,
            self.description,
            self.reference,
        )
        if not isinstance(self.lines, tuple) or any(
            not isinstance(line, PostingLine) for line in self.lines
        ):
            raise BookkeepingError(
                "invalid_posting", "Lines must be a tuple of PostingLine."
            )


@dataclass(frozen=True, slots=True)
class ValidatedLine:
    """Hold a normalized positive integer debit/credit instruction without state."""

    account_id: UUID
    side: _Side
    amount_minor: int

    def __post_init__(self) -> None:
        _require_uuid(self.account_id, "invalid_posting")
        if not isinstance(self.side, str) or self.side not in ("debit", "credit"):
            raise BookkeepingError("invalid_posting", "Side must be debit or credit.")
        if type(self.amount_minor) is not int or self.amount_minor <= 0:
            raise BookkeepingError(
                "invalid_amount", "Minor units must be a positive integer."
            )


@dataclass(frozen=True, slots=True)
class ValidatedPosting:
    """Hold balanced immutable instructions and book precision, without durability.

    validate_posting establishes account membership against the supplied account
    definitions. Construction alone cannot check those external definitions.
    """

    posting_id: UUID
    book_id: UUID
    effective_date: date
    description: str
    currency: str
    minor_unit_exponent: int
    lines: tuple[ValidatedLine, ...]
    debit_total_minor: int
    credit_total_minor: int
    reference: str | None = None

    def __post_init__(self) -> None:
        _require_posting_metadata(
            self.posting_id,
            self.book_id,
            self.effective_date,
            self.description,
            self.reference,
        )
        _require_currency(self.currency)
        _require_exponent(self.minor_unit_exponent)
        if (
            not isinstance(self.lines, tuple)
            or len(self.lines) < 2
            or any(not isinstance(line, ValidatedLine) for line in self.lines)
        ):
            raise BookkeepingError(
                "invalid_posting", "At least two normalized lines are required."
            )
        debit = credit = 0
        for line in self.lines:
            ValidatedLine.__post_init__(line)
            if line.side == "debit":
                debit += line.amount_minor
            else:
                credit += line.amount_minor
        if (
            type(self.debit_total_minor) is not int
            or type(self.credit_total_minor) is not int
            or self.debit_total_minor != debit
            or self.credit_total_minor != credit
            or debit == 0
            or debit != credit
        ):
            raise BookkeepingError(
                "unbalanced_posting",
                "Debit and credit totals must be equal and nonzero.",
            )


def validate_posting(
    book: Book, accounts: Mapping[UUID, Account], draft: PostingDraft
) -> ValidatedPosting:
    """Validate every input and return exact same-book balanced journal instructions.

    The function reads a detached account-definition snapshot and preserves line
    order. It never registers transactions, writes accounts or guarantees that a
    caller-supplied posting ID has not previously been used.
    """
    if not isinstance(book, Book):
        raise BookkeepingError("invalid_book", "Book must be a Book instance.")
    Book.__post_init__(book)
    if not isinstance(draft, PostingDraft):
        raise BookkeepingError(
            "invalid_posting", "Draft must be a PostingDraft instance."
        )
    PostingDraft.__post_init__(draft)
    if draft.book_id != book.book_id:
        raise BookkeepingError("invalid_posting", "Draft belongs to a different book.")
    if not isinstance(accounts, Mapping):
        raise BookkeepingError(
            "invalid_account", "Accounts must be a UUID-to-Account mapping."
        )
    definitions = dict(accounts)
    for account_id, account in definitions.items():
        _require_uuid(account_id, "invalid_account")
        if not isinstance(account, Account):
            raise BookkeepingError(
                "invalid_account", "Account definition must be an Account."
            )
        Account.__post_init__(account)
        if account_id != account.account_id:
            raise BookkeepingError(
                "invalid_account", "Account key and definition identity differ."
            )
        if account.book_id != book.book_id:
            raise BookkeepingError(
                "foreign_account", "Account belongs to a different book."
            )
    if len(draft.lines) < 2:
        raise BookkeepingError(
            "invalid_posting", "At least two posting lines are required."
        )
    lines = []
    debit = credit = 0
    for line in draft.lines:
        PostingLine.__post_init__(line)
        if line.account_id not in definitions:
            raise BookkeepingError(
                "unknown_account", "Posting line references an unknown account."
            )
        amount_minor = _amount_minor(line.amount, book.minor_unit_exponent)
        lines.append(ValidatedLine(line.account_id, line.side, amount_minor))
        if line.side == "debit":
            debit += amount_minor
        else:
            credit += amount_minor
    return ValidatedPosting(
        posting_id=draft.posting_id,
        book_id=book.book_id,
        effective_date=draft.effective_date,
        description=draft.description,
        reference=draft.reference,
        currency=book.currency,
        minor_unit_exponent=book.minor_unit_exponent,
        lines=tuple(lines),
        debit_total_minor=debit,
        credit_total_minor=credit,
    )


def account_deltas(validated: ValidatedPosting) -> dict[UUID, int]:
    """Return fresh debit-positive/credit-negative minor-unit deltas per account.

    Repeated accounts aggregate, including zero net deltas. The result represents
    this journal's instructions rather than a stored or normal-side balance.
    """
    if not isinstance(validated, ValidatedPosting):
        raise BookkeepingError(
            "invalid_posting", "Expected a ValidatedPosting instance."
        )
    ValidatedPosting.__post_init__(validated)
    deltas = {}
    for line in validated.lines:
        amount = line.amount_minor if line.side == "debit" else -line.amount_minor
        deltas[line.account_id] = deltas.get(line.account_id, 0) + amount
    return deltas
