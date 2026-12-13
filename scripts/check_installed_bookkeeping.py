"""Exercise the installed public core independently of the source checkout."""

import builtins
import sys
from datetime import date
from decimal import Decimal, Inexact, getcontext
from pathlib import Path
from uuid import uuid4


def main() -> None:
    """Prove public exports, installed origin and exact context-safe instructions."""
    original_import = builtins.__import__

    def guarded_import(name, *args, **kwargs):
        assert name.split(".")[0] not in {
            "pydantic",
            "sqlalchemy",
            "psycopg",
            "redis",
            "assistant_service",
        }, name
        return original_import(name, *args, **kwargs)

    builtins.__import__ = guarded_import
    context = getcontext()
    context.prec = 2
    for signal in context.traps:
        context.traps[signal] = True
    context.flags[Inexact] = True
    before = repr(context)

    import contador.bookkeeping as bookkeeping
    from contador.bookkeeping import (
        Account,
        Book,
        BookkeepingError,
        PostingDraft,
        PostingLine,
        ValidatedLine,
        ValidatedPosting,
        account_deltas,
        validate_posting,
    )

    assert (
        Path(bookkeeping.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    )
    book = Book(uuid4(), "Installed book")
    bank = Account(uuid4(), book.book_id, "Bank")
    income = Account(uuid4(), book.book_id, "Income")
    draft = PostingDraft(
        uuid4(),
        book.book_id,
        date(2026, 1, 2),
        "Installed example",
        (
            PostingLine(bank.account_id, "debit", Decimal("1234.56")),
            PostingLine(income.account_id, "credit", Decimal("1234.56")),
        ),
    )
    journal = validate_posting(
        book, {bank.account_id: bank, income.account_id: income}, draft
    )
    assert isinstance(journal, ValidatedPosting)
    assert isinstance(journal.lines[0], ValidatedLine)
    assert journal.debit_total_minor == journal.credit_total_minor == 123456
    assert account_deltas(journal) == {
        bank.account_id: 123456,
        income.account_id: -123456,
    }
    assert issubclass(BookkeepingError, ValueError)
    assert repr(context) == before
    print("Installed bookkeeping public API and exact-money smoke passed")


if __name__ == "__main__":
    main()
