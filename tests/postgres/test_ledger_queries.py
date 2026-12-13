from dataclasses import FrozenInstanceError, replace
from datetime import date, datetime
from decimal import Decimal, Inexact, localcontext
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from test_posting import prepared

from contador.bookkeeping import Account, Book
from contador.persistence.errors import PersistenceError
from contador.persistence.sqlalchemy import LedgerCursor, SqlAlchemyBookkeeper


async def populated(engine):
    book, accounts, draft = await prepared(engine, "100")
    drafts = [
        replace(draft, posting_id=UUID(int=20), effective_date=date(2026, 1, 2)),
        replace(
            draft,
            posting_id=UUID(int=10),
            effective_date=date(2026, 1, 2),
            lines=tuple(replace(line, amount=Decimal("40")) for line in draft.lines),
        ),
        replace(
            draft,
            posting_id=UUID(int=30),
            effective_date=date(2026, 1, 3),
            lines=tuple(replace(line, amount=Decimal("5")) for line in draft.lines),
        ),
    ]
    async with engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        for item in drafts:
            await adapter.post(item)
    return book, accounts, drafts


async def test_exact_inclusive_balance_and_later_backdating(postgres_engine):
    book, accounts, drafts = await populated(postgres_engine)
    bank, income = tuple(accounts)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        before = await adapter.balance(book.book_id, bank, as_of=date(2026, 1, 1))
        cutoff = await adapter.balance(book.book_id, bank, as_of=date(2026, 1, 2))
        total = await adapter.balance(book.book_id, income)
        assert (
            before.debit_total_minor,
            before.credit_total_minor,
            before.balance_minor,
        ) == (0, 0, 0)
        assert (cutoff.currency, cutoff.minor_unit_exponent, cutoff.balance_minor) == (
            "USD",
            2,
            14000,
        )
        assert cutoff.as_of == date(2026, 1, 2)
        assert total.balance_minor == -14500
        stored = await adapter.get_posting(book.book_id, drafts[0].posting_id)
        assert stored.kind == "standard" and stored.related_posting_id is None
        assert stored.recorded_at.utcoffset() is not None
        with pytest.raises(FrozenInstanceError):
            cutoff.balance_minor = 0
        await adapter.post(
            replace(drafts[-1], posting_id=uuid4(), effective_date=date(2026, 1, 1))
        )
        changed = await adapter.balance(book.book_id, bank, as_of=date(2026, 1, 2))
        assert changed.balance_minor == 14500


@pytest.mark.parametrize("limit", [1, 2, 200])
async def test_keyset_pages_are_ordered_scoped_and_complete(postgres_engine, limit):
    book, accounts, drafts = await populated(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        items = []
        cursor = None
        for _ in range(7):
            page = await adapter.ledger(book.book_id, limit=limit, cursor=cursor)
            assert isinstance(page.items, tuple)
            assert len(page.items) <= limit
            items.extend(page.items)
            if page.next_cursor is None:
                break
            cursor = page.next_cursor
        else:
            raise AssertionError("Fixed ledger dataset did not terminate")
        keys = [
            (item.effective_date, item.posting_id.int, item.line_no) for item in items
        ]
        assert keys == sorted(keys)
        assert len(keys) == len(set(keys)) == 6
        assert [item.posting_id.int for item in items] == [10, 10, 20, 20, 30, 30]
        assert all(item.book_id == book.book_id for item in items)
        assert all(item.kind == "standard" for item in items)
        assert all(
            item.delta_minor
            == (item.amount_minor if item.side == "debit" else -item.amount_minor)
            for item in items
        )
        page = await adapter.ledger(
            book.book_id,
            account_id=next(iter(accounts)),
            from_date=date(2026, 1, 2),
            through_date=date(2026, 1, 2),
        )
        assert len(page.items) == 2
        assert all(item.side == "debit" for item in page.items)
        with pytest.raises(FrozenInstanceError):
            page.items[0].amount_minor = 0


@pytest.mark.parametrize(
    "kwargs",
    [
        {"limit": 0},
        {"limit": 201},
        {"limit": True},
        {"limit": "2"},
        {"from_date": date(2026, 1, 3), "through_date": date(2026, 1, 2)},
        {"from_date": datetime(2026, 1, 1)},
        {"cursor": "bad"},
    ],
)
async def test_invalid_query_parameters(postgres_engine, kwargs):
    book, accounts, drafts = await populated(postgres_engine)
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).ledger(book.book_id, **kwargs)
    assert error.value.code == "invalid_query"


@pytest.mark.parametrize("change", ["book", "account", "dates", "position", "uuid"])
async def test_cursor_filter_and_position_validation(postgres_engine, change):
    book, accounts, drafts = await populated(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        cursor = (await adapter.ledger(book.book_id, limit=1)).next_cursor
        assert isinstance(cursor, LedgerCursor)
        if change == "book":
            cursor = replace(cursor, book_id=uuid4())
        elif change == "account":
            cursor = replace(cursor, account_id=next(iter(accounts)))
        elif change == "dates":
            cursor = replace(cursor, from_date=date(2026, 1, 1))
        elif change == "position":
            cursor = replace(cursor, line_no=-1)
        else:
            cursor = replace(cursor, posting_id="bad")
        with pytest.raises(PersistenceError) as error:
            await adapter.ledger(book.book_id, cursor=cursor)
        assert error.value.code == "invalid_query"


async def test_unknown_scope_is_not_found(postgres_engine):
    book, accounts, drafts = await populated(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        for operation in (
            lambda: adapter.get_posting(book.book_id, uuid4()),
            lambda: adapter.balance(book.book_id, uuid4()),
            lambda: adapter.ledger(uuid4()),
            lambda: adapter.ledger(book.book_id, account_id=uuid4()),
        ):
            with pytest.raises(PersistenceError) as error:
                await operation()
            assert error.value.code == "not_found"


async def test_exact_read_totals_can_exceed_per_posting_storage_limit(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine, "9" * 36 + ".99")
    with localcontext() as context:
        context.prec = 2
        for signal in context.traps:
            context.traps[signal] = True
        context.flags[Inexact] = True
        before = repr(context)
        async with postgres_engine.begin() as connection:
            adapter = SqlAlchemyBookkeeper(connection)
            await adapter.post(draft)
            await adapter.post(replace(draft, posting_id=uuid4()))
            result = await adapter.balance(book.book_id, next(iter(accounts)))
            assert result.balance_minor == 2 * (10**38 - 1)
            assert len((await adapter.ledger(book.book_id)).items) == 4
        assert repr(context) == before


async def test_maximum_page_uses_limit_plus_one_in_database(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine, "1")
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        for identity in range(1, 102):
            await adapter.post(replace(draft, posting_id=UUID(int=identity)))
    observed = []

    def bound(connection, cursor, statement, parameters, context, executemany):
        if "ORDER BY contador_postings.effective_date" in statement:
            assert "LIMIT" in statement
            observed.append(parameters)

    sa.event.listen(postgres_engine.sync_engine, "before_cursor_execute", bound)
    try:
        async with postgres_engine.begin() as connection:
            adapter = SqlAlchemyBookkeeper(connection)
            first = await adapter.ledger(book.book_id, limit=200)
            assert len(first.items) == 200 and first.next_cursor is not None
            second = await adapter.ledger(
                book.book_id, limit=200, cursor=first.next_cursor
            )
            assert len(second.items) == 2 and second.next_cursor is None
        assert len(observed) == 2
        assert all(201 in parameters.values() for parameters in observed)
    finally:
        sa.event.remove(postgres_engine.sync_engine, "before_cursor_execute", bound)


async def test_existing_book_scopes_can_reuse_posting_and_account_ids(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine, "100")
    other = Book(uuid4(), "Other book", currency="EUR")
    other_draft = replace(
        draft,
        book_id=other.book_id,
        lines=tuple(replace(line, amount=Decimal("40")) for line in draft.lines),
    )
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.register_book(other)
        for account in accounts.values():
            await adapter.register_account(
                Account(account.account_id, other.book_id, account.name)
            )
        await adapter.post(draft)
        await adapter.post(other_draft)
        account_id = next(iter(accounts))
        assert (await adapter.balance(book.book_id, account_id)).balance_minor == 10000
        other_balance = await adapter.balance(other.book_id, account_id)
        assert (other_balance.currency, other_balance.balance_minor) == ("EUR", 4000)
        first = await adapter.ledger(book.book_id, limit=1)
        second = await adapter.ledger(other.book_id)
        assert len(second.items) == 2
        assert all(item.book_id == other.book_id for item in second.items)
        assert (
            await adapter.get_posting(other.book_id, draft.posting_id)
        ).posting.currency == "EUR"
        with pytest.raises(PersistenceError) as error:
            await adapter.ledger(other.book_id, cursor=first.next_cursor)
        assert error.value.code == "invalid_query"
