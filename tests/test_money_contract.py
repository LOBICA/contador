import subprocess
import sys
import textwrap
from dataclasses import FrozenInstanceError
from datetime import date, datetime
from decimal import ROUND_DOWN, Decimal, Inexact, localcontext
from uuid import uuid4

import pytest

from contador.bookkeeping import (
    Account,
    Book,
    BookkeepingError,
    PostingDraft,
    PostingLine,
    _amount_minor,
)


@pytest.mark.parametrize(
    "amount,exponent,expected",
    [
        ("1234.56", 2, 123456),
        ("12345678901234567890.12", 2, 1234567890123456789012),
        ("1.2300", 2, 123),
        ("42", 0, 42),
        ("42.000", 0, 42),
        ("1.234", 3, 1234),
        ("0.000001", 6, 1),
        ("1E+8", 2, 10000000000),
    ],
)
def test_exact_minor_units_ignore_hostile_decimal_context(amount, exponent, expected):
    with localcontext() as context:
        context.prec = 2
        context.rounding = ROUND_DOWN
        for signal in context.traps:
            context.traps[signal] = True
        context.flags[Inexact] = True
        before = (
            context.prec,
            context.rounding,
            dict(context.traps),
            dict(context.flags),
            context.Emin,
            context.Emax,
        )
        assert _amount_minor(Decimal(amount), exponent) == expected
        after = (
            context.prec,
            context.rounding,
            dict(context.traps),
            dict(context.flags),
            context.Emin,
            context.Emax,
        )
        assert after == before


@pytest.mark.parametrize(
    "amount",
    [
        Decimal("1.001"),
        Decimal("1E-999999999"),
        Decimal("NaN"),
        Decimal("sNaN"),
        Decimal("Infinity"),
        Decimal("-Infinity"),
        Decimal("0"),
        Decimal("-0"),
        Decimal("-1"),
        1.23,
        True,
        1,
        "1.23",
        None,
    ],
)
def test_invalid_amounts_raise_stable_code_without_context_side_effect(amount):
    with localcontext() as context:
        for signal in context.traps:
            context.traps[signal] = True
        before = dict(context.flags)
        with pytest.raises(BookkeepingError) as error:
            _amount_minor(amount, 2)
        assert error.value.code == "invalid_amount"
        assert dict(context.flags) == before


def test_immutable_dtos_preserve_caller_identity_and_order():
    book = Book(uuid4(), "General book")
    account = Account(uuid4(), book.book_id, "Bank")
    lines = (
        PostingLine(account.account_id, "debit", Decimal("1.23")),
        PostingLine(account.account_id, "credit", Decimal("1.23")),
    )
    draft = PostingDraft(uuid4(), book.book_id, date(2026, 1, 2), "Example", lines)
    assert (book.currency, book.minor_unit_exponent) == ("USD", 2)
    assert draft.lines is lines
    assert draft.lines[0] is lines[0]
    assert draft.reference is None
    for value, name, replacement in (
        (book, "name", "Changed"),
        (account, "book_id", uuid4()),
        (lines[0], "amount", Decimal("2")),
        (draft, "description", "Changed"),
    ):
        with pytest.raises(FrozenInstanceError):
            setattr(value, name, replacement)


@pytest.mark.parametrize("currency", ["usd", "US", "USDD", "U$D", "ÄBC", "", None])
def test_invalid_book_currency(currency):
    with pytest.raises(BookkeepingError) as error:
        Book(uuid4(), "Book", currency=currency)
    assert error.value.code == "invalid_book"


@pytest.mark.parametrize("exponent", [-1, 7, True, 2.0, "2", None])
def test_invalid_book_precision(exponent):
    with pytest.raises(BookkeepingError) as error:
        Book(uuid4(), "Book", minor_unit_exponent=exponent)
    assert error.value.code == "invalid_book"


@pytest.mark.parametrize("exponent", range(7))
def test_books_accept_declared_precision_without_currency_catalog(exponent):
    book = Book(uuid4(), "Book", currency="ZZZ", minor_unit_exponent=exponent)
    assert book.currency == "ZZZ"
    assert book.minor_unit_exponent == exponent


@pytest.mark.parametrize(
    "factory,code",
    [
        (lambda: Book("not-a-uuid", "Book"), "invalid_book"),
        (lambda: Book(uuid4(), "  "), "invalid_book"),
        (lambda: Account("not-a-uuid", uuid4(), "Bank"), "invalid_account"),
        (lambda: Account(uuid4(), "not-a-uuid", "Bank"), "invalid_account"),
        (lambda: Account(uuid4(), uuid4(), ""), "invalid_account"),
        (lambda: PostingLine("not-a-uuid", "debit", Decimal("1")), "invalid_posting"),
        (lambda: PostingLine(uuid4(), "invalid", Decimal("1")), "invalid_posting"),
        (lambda: PostingLine(uuid4(), True, Decimal("1")), "invalid_posting"),
        (lambda: PostingLine(uuid4(), "debit", 1.0), "invalid_amount"),
        (
            lambda: PostingDraft("bad", uuid4(), date.today(), "Example", ()),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), "bad", date.today(), "Example", ()),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), uuid4(), datetime.now(), "Example", ()),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), uuid4(), "2026-01-02", "Example", ()),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), uuid4(), date.today(), " ", ()),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), uuid4(), date.today(), "Example", []),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), uuid4(), date.today(), "Example", ("bad",)),
            "invalid_posting",
        ),
        (
            lambda: PostingDraft(uuid4(), uuid4(), date.today(), "Example", (), 1),
            "invalid_posting",
        ),
    ],
)
def test_invalid_intrinsic_fields(factory, code):
    with pytest.raises(BookkeepingError) as error:
        factory()
    assert isinstance(error.value, ValueError)
    assert error.value.code == code


@pytest.mark.parametrize(
    "module",
    ["contador.bookkeeping", "contador.core.entities", "contador.core.manager"],
)
def test_import_preserves_complete_decimal_context(module):
    script = textwrap.dedent(
        """
        import importlib
        import sys
        from decimal import getcontext, Inexact, ROUND_DOWN

        context = getcontext()
        context.prec = 2
        context.rounding = ROUND_DOWN
        for signal in context.traps:
            context.traps[signal] = True
        context.flags[Inexact] = True
        before = repr(context)
        importlib.import_module(sys.argv[1])
        assert repr(context) == before, (before, repr(context))
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script, module],
        text=True,
        capture_output=True,
        timeout=10,
        check=False,
    )
    assert result.returncode == 0, result.stderr
