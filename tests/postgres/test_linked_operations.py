from dataclasses import replace
from datetime import date
from decimal import Decimal, Inexact, localcontext
from uuid import uuid4

import pytest
import sqlalchemy as sa
from test_posting import prepared

from contador.bookkeeping import (
    Account,
    Book,
    BookkeepingError,
    PostingDraft,
    PostingLine,
)
from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper


async def test_opening_receipt_reversal_example_and_immutable_original(postgres_engine):
    book, accounts, opening = await prepared(postgres_engine, "100")
    opening = replace(opening, reference="cutover-2026")
    receipt = replace(
        opening,
        posting_id=uuid4(),
        effective_date=date(2026, 1, 3),
        reference="receipt",
        lines=tuple(replace(line, amount=Decimal("40")) for line in opening.lines),
    )
    bank = next(iter(accounts))
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        assert not (await adapter.post_opening(opening)).replayed
        assert (await adapter.post_opening(opening)).replayed
        await adapter.post(receipt)
        original = await adapter.get_posting(book.book_id, receipt.posting_id)
        assert (await adapter.balance(book.book_id, bank)).balance_minor == 14000
        reversal_id = uuid4()
        result = await adapter.reverse(
            book.book_id,
            receipt.posting_id,
            posting_id=reversal_id,
            effective_date=date(2026, 1, 4),
            description="Correct receipt",
            reference="reason",
        )
        assert not result.replayed
        assert (
            await adapter.balance(book.book_id, bank, as_of=date(2026, 1, 3))
        ).balance_minor == 14000
        assert (await adapter.balance(book.book_id, bank)).balance_minor == 10000
        assert await adapter.get_posting(book.book_id, receipt.posting_id) == original
        stored = await adapter.get_posting(book.book_id, reversal_id)
        assert (stored.kind, stored.related_posting_id) == (
            "reversal",
            receipt.posting_id,
        )
        assert [
            (line.account_id, line.amount_minor) for line in stored.posting.lines
        ] == [(line.account_id, line.amount_minor) for line in original.posting.lines]
        assert [line.side for line in stored.posting.lines] == ["credit", "debit"]
        replay = await adapter.reverse(
            book.book_id,
            receipt.posting_id,
            posting_id=reversal_id,
            effective_date=date(2026, 1, 4),
            description="Correct receipt",
            reference="reason",
        )
        assert replay.replayed and replay.posting == result.posting


async def test_adjustments_are_multiple_and_can_link_an_existing_correction(
    postgres_engine,
):
    book, accounts, draft = await prepared(postgres_engine, "100")
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.post(draft)
        original = await adapter.get_posting(book.book_id, draft.posting_id)
        first = replace(
            draft,
            posting_id=uuid4(),
            lines=tuple(replace(line, amount=Decimal("5")) for line in draft.lines),
        )
        second = replace(first, posting_id=uuid4())
        third = replace(first, posting_id=uuid4())
        await adapter.post_adjustment(draft.posting_id, first)
        await adapter.post_adjustment(draft.posting_id, second)
        await adapter.post_adjustment(first.posting_id, third)
        assert (await adapter.post_adjustment(draft.posting_id, first)).replayed
        assert (
            await adapter.get_posting(book.book_id, third.posting_id)
        ).related_posting_id == first.posting_id
        assert await adapter.get_posting(book.book_id, draft.posting_id) == original


@pytest.mark.parametrize("reference", [None, "", " \t\n"])
async def test_opening_requires_nonblank_source_without_writes(
    postgres_engine, reference
):
    book, accounts, draft = await prepared(postgres_engine)
    with pytest.raises(BookkeepingError) as error:
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).post_opening(
                replace(draft, reference=reference)
            )
    assert error.value.code == "invalid_posting"
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 0
        )


async def test_opening_batches_use_explicit_identity_not_reference_uniqueness(
    postgres_engine,
):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        assert not (await adapter.post_opening(draft)).replayed
        assert not (
            await adapter.post_opening(replace(draft, posting_id=uuid4()))
        ).replayed
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 2
        )


@pytest.mark.parametrize(
    "case",
    [
        "standard_as_opening",
        "opening_as_standard",
        "adjustment_as_standard",
        "different_link",
    ],
)
async def test_kind_and_link_are_canonical_replay_content(postgres_engine, case):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.post(draft)
        other = replace(draft, posting_id=uuid4())
        await adapter.post(other)
        changed = replace(draft, posting_id=uuid4())
        if case == "opening_as_standard":
            await adapter.post_opening(changed)
        elif case in ("adjustment_as_standard", "different_link"):
            await adapter.post_adjustment(draft.posting_id, changed)
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            adapter = SqlAlchemyBookkeeper(connection)
            if case == "standard_as_opening":
                await adapter.post_opening(draft)
            elif case == "different_link":
                await adapter.post_adjustment(other.posting_id, changed)
            else:
                await adapter.post(changed)
    assert error.value.code == "idempotency_conflict"


@pytest.mark.parametrize("kind", ["adjustment", "reversal"])
@pytest.mark.parametrize("case", ["self", "unknown", "foreign", "invalid_type"])
async def test_invalid_original_links_have_no_effect(postgres_engine, kind, case):
    book, accounts, draft = await prepared(postgres_engine)
    related = uuid4()
    if case == "self":
        related = draft.posting_id
    elif case == "invalid_type":
        related = "bad"
    elif case == "foreign":
        other_book, other_accounts, other_draft = await prepared(postgres_engine)
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).post(other_draft)
        related = other_draft.posting_id
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            adapter = SqlAlchemyBookkeeper(connection)
            if kind == "adjustment":
                await adapter.post_adjustment(related, draft)
            else:
                await adapter.reverse(
                    book.book_id,
                    related,
                    posting_id=draft.posting_id,
                    effective_date=date(2026, 1, 4),
                    description="Reverse",
                )
    assert error.value.code == "invalid_link"
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(
                sa.select(sa.func.count())
                .select_from(schema.postings)
                .where(schema.postings.c.book_id == book.book_id)
            )
            == 0
        )


@pytest.mark.parametrize("kind", ["opening", "adjustment", "reversal"])
async def test_caller_application_and_linked_post_roll_back_together(
    postgres_engine, kind
):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        await SqlAlchemyBookkeeper(connection).post(draft)
    new = replace(draft, posting_id=uuid4())
    with pytest.raises(RuntimeError, match="outer failure"):
        async with postgres_engine.begin() as connection:
            await connection.execute(
                sa.text("INSERT INTO client_operations VALUES ('linked')")
            )
            adapter = SqlAlchemyBookkeeper(connection)
            if kind == "opening":
                await adapter.post_opening(new)
            elif kind == "adjustment":
                await adapter.post_adjustment(draft.posting_id, new)
            else:
                await adapter.reverse(
                    book.book_id,
                    draft.posting_id,
                    posting_id=new.posting_id,
                    effective_date=date(2026, 1, 4),
                    description="Reverse",
                )
            raise RuntimeError("outer failure")
    async with postgres_engine.begin() as connection:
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
            == 0
        )


@pytest.mark.parametrize(
    "exponent,amount",
    [
        (0, "12345678901234567890"),
        (3, "12345678901234567890.123"),
        (6, "12345678901234567890.123456"),
    ],
)
async def test_reversal_reconstructs_exact_decimal_without_context_side_effect(
    postgres_engine, exponent, amount
):
    book = Book(uuid4(), "Exact reversal", minor_unit_exponent=exponent)
    bank, income = Account(uuid4(), book.book_id, "Bank"), Account(
        uuid4(), book.book_id, "Income"
    )
    draft = PostingDraft(
        uuid4(),
        book.book_id,
        date(2026, 1, 1),
        "Original",
        (
            PostingLine(bank.account_id, "debit", Decimal(amount)),
            PostingLine(income.account_id, "credit", Decimal(amount)),
        ),
    )
    with localcontext() as context:
        context.prec = 2
        for signal in context.traps:
            context.traps[signal] = True
        context.flags[Inexact] = True
        before = repr(context)
        async with postgres_engine.begin() as connection:
            adapter = SqlAlchemyBookkeeper(connection)
            await adapter.register_book(book)
            await adapter.register_account(bank)
            await adapter.register_account(income)
            original = await adapter.post(draft)
            reversed_post = await adapter.reverse(
                book.book_id,
                draft.posting_id,
                posting_id=uuid4(),
                effective_date=date(2026, 1, 2),
                description="Exact reverse",
            )
            assert [line.amount_minor for line in original.posting.lines] == [
                line.amount_minor for line in reversed_post.posting.lines
            ]
            assert (
                await adapter.balance(book.book_id, bank.account_id)
            ).balance_minor == 0
        assert repr(context) == before
