from copy import deepcopy
from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal, Inexact, localcontext
from types import MappingProxyType
from uuid import uuid4

import pytest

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


def example(amount="1234.56", exponent=2):
    book = Book(uuid4(), "Book", minor_unit_exponent=exponent)
    bank = Account(uuid4(), book.book_id, "Bank")
    income = Account(uuid4(), book.book_id, "Income")
    accounts = {bank.account_id: bank, income.account_id: income}
    draft = PostingDraft(
        uuid4(),
        book.book_id,
        date(2026, 1, 2),
        "Receipt",
        (
            PostingLine(bank.account_id, "debit", Decimal(amount)),
            PostingLine(income.account_id, "credit", Decimal(amount)),
        ),
        "external-reference",
    )
    return book, accounts, draft


@pytest.mark.parametrize(
    "amount,exponent,expected",
    [
        ("1234.56", 2, 123456),
        ("12345678901234567890.12", 2, 1234567890123456789012),
        ("123", 0, 123),
        ("1.234", 3, 1234),
    ],
)
def test_public_journal_contract_and_deltas_ignore_decimal_context(
    amount, exponent, expected
):
    book, accounts, draft = example(amount, exponent)
    before = deepcopy((book, accounts, draft))
    with localcontext() as context:
        context.prec = 2
        for signal in context.traps:
            context.traps[signal] = True
        context.flags[Inexact] = True
        state = repr(context)
        validated = validate_posting(book, MappingProxyType(accounts), draft)
        deltas = account_deltas(validated)
        assert repr(context) == state
    assert (book, accounts, draft) == before
    assert validated.posting_id == draft.posting_id
    assert validated.book_id == book.book_id
    assert validated.effective_date == draft.effective_date
    assert validated.description == draft.description
    assert validated.reference == draft.reference
    assert validated.currency == book.currency
    assert validated.minor_unit_exponent == exponent
    assert validated.debit_total_minor == validated.credit_total_minor == expected
    assert tuple(line.account_id for line in validated.lines) == tuple(
        line.account_id for line in draft.lines
    )
    assert deltas == {
        draft.lines[0].account_id: expected,
        draft.lines[1].account_id: -expected,
    }
    deltas.clear()
    assert account_deltas(validated)[draft.lines[0].account_id] == expected
    with pytest.raises(FrozenInstanceError):
        validated.reference = "Changed"
    with pytest.raises(FrozenInstanceError):
        validated.lines[0].amount_minor = 0


def test_repeated_account_lines_aggregate_in_submitted_order():
    book, accounts, draft = example()
    bank, income = tuple(accounts)
    draft = replace(
        draft,
        lines=(
            PostingLine(bank, "debit", Decimal("12")),
            PostingLine(income, "credit", Decimal("5")),
            PostingLine(bank, "credit", Decimal("2")),
            PostingLine(income, "credit", Decimal("5")),
        ),
    )
    validated = validate_posting(book, accounts, draft)
    assert [line.amount_minor for line in validated.lines] == [1200, 500, 200, 500]
    assert account_deltas(validated) == {bank: 1000, income: -1000}


@pytest.mark.parametrize(
    "change,code",
    [
        ("wrong_book_type", "invalid_book"),
        ("wrong_accounts_type", "invalid_account"),
        ("wrong_draft_type", "invalid_posting"),
        ("draft_foreign_book", "invalid_posting"),
        ("unknown_account", "unknown_account"),
        ("foreign_account", "foreign_account"),
        ("account_key_mismatch", "invalid_account"),
        ("invalid_account_key", "invalid_account"),
        ("invalid_account_value", "invalid_account"),
        ("empty", "invalid_posting"),
        ("single_line", "invalid_posting"),
        ("only_debits", "unbalanced_posting"),
        ("unequal", "unbalanced_posting"),
        ("fractional", "invalid_amount"),
    ],
)
def test_invalid_journals_leave_all_inputs_unchanged(change, code):
    book, accounts, draft = example("1")
    bank = draft.lines[0].account_id
    if change == "wrong_book_type":
        book = None
    elif change == "wrong_accounts_type":
        accounts = []
    elif change == "wrong_draft_type":
        draft = None
    elif change == "draft_foreign_book":
        draft = replace(draft, book_id=uuid4())
    elif change == "unknown_account":
        del accounts[bank]
    elif change == "foreign_account":
        accounts[bank] = replace(accounts[bank], book_id=uuid4())
    elif change == "account_key_mismatch":
        accounts[bank] = replace(accounts[bank], account_id=uuid4())
    elif change == "invalid_account_key":
        accounts["bad"] = accounts.pop(bank)
    elif change == "invalid_account_value":
        accounts[bank] = None
    elif change == "empty":
        draft = replace(draft, lines=())
    elif change == "single_line":
        draft = replace(draft, lines=draft.lines[:1])
    elif change == "only_debits":
        draft = replace(
            draft, lines=tuple(replace(line, side="debit") for line in draft.lines)
        )
    elif change == "unequal":
        draft = replace(
            draft, lines=(replace(draft.lines[0], amount=Decimal("2")), draft.lines[1])
        )
    elif change == "fractional":
        draft = replace(
            draft,
            lines=tuple(replace(line, amount=Decimal("1.001")) for line in draft.lines),
        )
    snapshot = deepcopy((book, accounts, draft))
    with pytest.raises(BookkeepingError) as error:
        validate_posting(book, accounts, draft)
    assert error.value.code == code
    assert (book, accounts, draft) == snapshot


def test_invalid_intrinsic_fields_are_rechecked_at_validation_boundary():
    book, accounts, draft = example()
    # Simulate an object reconstructed without its constructor validation.
    object.__setattr__(draft.lines[0], "side", "invalid")
    snapshot = deepcopy((book, accounts, draft))
    with pytest.raises(BookkeepingError) as error:
        validate_posting(book, accounts, draft)
    assert error.value.code == "invalid_posting"
    assert (book, accounts, draft) == snapshot


def test_same_account_on_both_sides_has_zero_net_delta():
    book, accounts, draft = example("1")
    account_id = draft.lines[0].account_id
    draft = replace(
        draft,
        lines=(
            draft.lines[0],
            replace(draft.lines[1], account_id=account_id),
        ),
    )
    assert account_deltas(validate_posting(book, accounts, draft)) == {account_id: 0}


@pytest.mark.parametrize("amount", [True, 0, -1, Decimal("1"), "1"])
def test_normalized_lines_require_positive_integer_units(amount):
    with pytest.raises(BookkeepingError) as error:
        ValidatedLine(uuid4(), "debit", amount)
    assert error.value.code == "invalid_amount"


def test_normalized_output_rejects_invalid_totals_and_mutable_lines():
    book, accounts, draft = example()
    validated = validate_posting(book, accounts, draft)
    assert isinstance(validated, ValidatedPosting)
    with pytest.raises(BookkeepingError) as error:
        replace(validated, debit_total_minor=validated.debit_total_minor + 1)
    assert error.value.code == "unbalanced_posting"
    with pytest.raises(BookkeepingError) as error:
        replace(validated, lines=list(validated.lines))
    assert error.value.code == "invalid_posting"
    with pytest.raises(BookkeepingError) as error:
        account_deltas(draft)
    assert error.value.code == "invalid_posting"
