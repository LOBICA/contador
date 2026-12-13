from dataclasses import FrozenInstanceError, replace
from datetime import date
from decimal import Decimal, Inexact, localcontext
from uuid import uuid4

import pytest
import sqlalchemy as sa

from contador.bookkeeping import (
    Account,
    Book,
    BookkeepingError,
    PostingDraft,
    PostingLine,
    account_deltas,
    validate_posting,
)
from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper


async def prepared(engine, amount="1234.56"):
    book = Book(uuid4(), "Posting book")
    bank = Account(uuid4(), book.book_id, "Bank")
    income = Account(uuid4(), book.book_id, "Income")
    async with engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.register_book(book)
        await adapter.register_account(bank)
        await adapter.register_account(income)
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
    return book, {bank.account_id: bank, income.account_id: income}, draft


async def balances(connection, book_id):
    signed = sa.case(
        (schema.lines.c.side == "debit", schema.lines.c.amount_minor),
        else_=-schema.lines.c.amount_minor,
    )
    rows = await connection.execute(
        sa.select(schema.lines.c.account_id, sa.func.sum(signed))
        .where(schema.lines.c.book_id == book_id)
        .group_by(schema.lines.c.account_id)
    )
    return {row[0]: int(row[1]) for row in rows}


async def test_commit_replay_and_reopened_exact_balances(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        await connection.execute(
            sa.text("INSERT INTO client_operations VALUES ('journal')")
        )
        result = await SqlAlchemyBookkeeper(connection).post(draft)
        assert result.posting == validate_posting(book, accounts, draft)
        assert result.replayed is False
        with pytest.raises(FrozenInstanceError):
            result.replayed = True
    async with postgres_engine.begin() as connection:
        replay = await SqlAlchemyBookkeeper(connection).post(
            replace(
                draft,
                lines=tuple(
                    replace(line, amount=Decimal("1234.5600")) for line in draft.lines
                ),
            )
        )
        assert replay.replayed is True
        assert replay.posting == result.posting
        assert await balances(connection, book.book_id) == account_deltas(
            result.posting
        )
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 1
        )
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.lines)
            )
            == 2
        )
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 1
        )


@pytest.mark.parametrize(
    "field", ["description", "reference", "effective_date", "line_order", "amount"]
)
async def test_changed_canonical_content_conflicts_without_overwrite(
    postgres_engine, field
):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        original = await SqlAlchemyBookkeeper(connection).post(draft)
    if field == "description":
        changed = replace(draft, description="Changed")
    elif field == "reference":
        changed = replace(draft, reference=None)
    elif field == "effective_date":
        changed = replace(draft, effective_date=date(2026, 1, 3))
    elif field == "line_order":
        changed = replace(draft, lines=tuple(reversed(draft.lines)))
    else:
        changed = replace(
            draft,
            lines=tuple(replace(line, amount=Decimal("2")) for line in draft.lines),
        )
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).post(changed)
    assert error.value.code == "idempotency_conflict"
    async with postgres_engine.begin() as connection:
        assert (
            await SqlAlchemyBookkeeper(connection).post(draft)
        ).posting == original.posting
        assert await balances(connection, book.book_id) == account_deltas(
            original.posting
        )


@pytest.mark.parametrize(
    "case,code",
    [
        ("asserted_validated", "invalid_posting"),
        ("unknown_book", "not_found"),
        ("unknown_account", "unknown_account"),
        ("fraction", "invalid_amount"),
        ("forged_side", "invalid_posting"),
        ("unbalanced", "unbalanced_posting"),
        ("line_limit", "storage_limit"),
        ("total_limit", "storage_limit"),
    ],
)
async def test_invalid_posting_has_no_insert_effect(postgres_engine, case, code):
    book, accounts, draft = await prepared(postgres_engine)
    if case == "asserted_validated":
        draft = validate_posting(book, accounts, draft)
    elif case == "unknown_book":
        draft = replace(draft, book_id=uuid4())
    elif case == "unknown_account":
        draft = replace(
            draft, lines=(replace(draft.lines[0], account_id=uuid4()), draft.lines[1])
        )
    elif case == "fraction":
        draft = replace(
            draft,
            lines=tuple(replace(line, amount=Decimal("1.001")) for line in draft.lines),
        )
    elif case == "forged_side":
        object.__setattr__(draft.lines[0], "side", "bad")
    elif case == "unbalanced":
        draft = replace(
            draft, lines=(replace(draft.lines[0], amount=Decimal("1")), draft.lines[1])
        )
    elif case == "line_limit":
        draft = replace(
            draft,
            lines=tuple(replace(line, amount=Decimal("1E+36")) for line in draft.lines),
        )
    elif case == "total_limit":
        lines = tuple(replace(line, amount=Decimal("5E+35")) for line in draft.lines)
        draft = replace(draft, lines=lines + lines)
    inserts = []

    def observed(connection, statement, multiparams, params, options):
        if isinstance(statement, sa.sql.dml.Insert):
            inserts.append(statement.table.name)

    sa.event.listen(postgres_engine.sync_engine, "before_execute", observed)
    try:
        with pytest.raises(BookkeepingError) as error:
            async with postgres_engine.begin() as connection:
                await SqlAlchemyBookkeeper(connection).post(draft)
        assert error.value.code == code
    finally:
        sa.event.remove(postgres_engine.sync_engine, "before_execute", observed)
    assert inserts == []
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 0
        )
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.lines)
            )
            == 0
        )


async def test_38_digit_storage_is_exact_under_hostile_context(postgres_engine):
    amount = "9" * 36 + ".99"
    book, accounts, draft = await prepared(postgres_engine, amount)
    with localcontext() as context:
        context.prec = 2
        for signal in context.traps:
            context.traps[signal] = True
        context.flags[Inexact] = True
        before = repr(context)
        async with postgres_engine.begin() as connection:
            result = await SqlAlchemyBookkeeper(connection).post(draft)
        async with postgres_engine.begin() as connection:
            replay = await SqlAlchemyBookkeeper(connection).post(draft)
            assert replay.posting == result.posting
            assert await balances(connection, book.book_id) == account_deltas(
                result.posting
            )
        assert repr(context) == before
    assert result.posting.debit_total_minor == 10**38 - 1
