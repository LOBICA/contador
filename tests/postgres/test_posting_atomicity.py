import asyncio
from dataclasses import replace
from decimal import Decimal
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession
from test_posting import balances, prepared

from contador.bookkeeping import Account, Book, account_deltas, validate_posting
from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.sqlalchemy import PostingResult, SqlAlchemyBookkeeper


@pytest.mark.parametrize("case", ["identical", "conflicting", "winner_rollback"])
async def test_independent_connections_wait_for_unique_claim(postgres_engine, case):
    book, accounts, draft = await prepared(postgres_engine, "10")
    contender_draft = (
        draft
        if case == "identical"
        else replace(
            draft,
            lines=tuple(replace(line, amount=Decimal("11")) for line in draft.lines),
        )
    )
    posted = asyncio.Event()
    contender_ready = asyncio.Event()
    release = asyncio.Event()
    pids = {}

    class RollbackWinner(Exception):
        pass

    async def winner():
        try:
            async with postgres_engine.begin() as connection:
                pids["winner"] = await connection.scalar(
                    sa.text("SELECT pg_backend_pid()")
                )
                result = await SqlAlchemyBookkeeper(connection).post(draft)
                posted.set()
                await asyncio.wait_for(release.wait(), timeout=5)
                if case == "winner_rollback":
                    raise RollbackWinner()
            return result
        except RollbackWinner:
            return result

    async def contender():
        await asyncio.wait_for(posted.wait(), timeout=5)
        try:
            async with postgres_engine.begin() as connection:
                pids["contender"] = await connection.scalar(
                    sa.text("SELECT pg_backend_pid()")
                )
                contender_ready.set()
                result = await SqlAlchemyBookkeeper(connection).post(contender_draft)
            return result
        except PersistenceError as error:
            return error

    async def observe_native_wait():
        async with postgres_engine.begin() as observer:
            for _ in range(50):
                blockers = await observer.scalar(
                    sa.text("SELECT pg_blocking_pids(:pid)"), {"pid": pids["contender"]}
                )
                if pids["winner"] in blockers:
                    return
                await asyncio.sleep(0.02)
        raise AssertionError("Contender never waited for the winner's unique claim")

    tasks = [asyncio.create_task(winner()), asyncio.create_task(contender())]
    try:
        await asyncio.wait_for(contender_ready.wait(), timeout=5)
        assert pids["winner"] != pids["contender"]
        await asyncio.wait_for(observe_native_wait(), timeout=3)
        assert not tasks[1].done()
        release.set()
        first, second = await asyncio.wait_for(asyncio.gather(*tasks), timeout=5)
    finally:
        release.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.wait_for(
            asyncio.gather(*tasks, return_exceptions=True), timeout=5
        )
    assert first.replayed is False
    if case == "conflicting":
        assert isinstance(second, PersistenceError)
        assert second.code == "idempotency_conflict"
    else:
        assert isinstance(second, PostingResult)
        assert second.replayed is (case == "identical")
        if case == "identical":
            assert second.posting == first.posting
    expected_draft = contender_draft if case == "winner_rollback" else draft
    expected = validate_posting(book, accounts, expected_draft)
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
        assert await balances(connection, book.book_id) == account_deltas(expected)
        assert (
            await SqlAlchemyBookkeeper(connection).post(expected_draft)
        ).posting == expected


@pytest.mark.parametrize("stage", ["after_header", "after_partial_line", "cancelled"])
async def test_failure_rolls_back_application_header_and_partial_lines(
    postgres_engine, stage
):
    book, accounts, draft = await prepared(postgres_engine)
    normalized = validate_posting(book, accounts, draft)
    injected = False
    failure = RuntimeError("injected after header")
    cancelled = asyncio.CancelledError("injected cancellation")

    def inject(connection, statement, multiparams, params, options):
        nonlocal injected
        if (
            injected
            or not isinstance(statement, sa.sql.dml.Insert)
            or statement.table.name != "contador_lines"
        ):
            return
        injected = True
        assert (
            connection.scalar(sa.select(sa.func.count()).select_from(schema.postings))
            == 1
        )
        assert connection.scalar(sa.text("SELECT count(*) FROM client_operations")) == 1
        if stage == "after_header":
            raise failure
        if stage == "cancelled":
            raise cancelled
        first = normalized.lines[0]
        connection.execute(
            schema.lines.insert().values(
                book_id=book.book_id,
                posting_id=draft.posting_id,
                line_no=0,
                account_id=first.account_id,
                side=first.side,
                amount_minor=first.amount_minor,
            )
        )
        assert (
            connection.scalar(sa.select(sa.func.count()).select_from(schema.lines)) == 1
        )
        connection.execute(sa.text("SELECT 1 / 0"))

    sa.event.listen(postgres_engine.sync_engine, "before_execute", inject)
    try:
        expected_error = (
            RuntimeError
            if stage == "after_header"
            else asyncio.CancelledError if stage == "cancelled" else sa.exc.DBAPIError
        )
        with pytest.raises(expected_error) as error:
            async with postgres_engine.begin() as connection:
                await connection.execute(
                    sa.text("INSERT INTO client_operations VALUES ('failed-post')")
                )
                await SqlAlchemyBookkeeper(connection).post(draft)
        if stage == "after_header":
            assert error.value is failure
        elif stage == "cancelled":
            assert error.value is cancelled
        else:
            assert error.value.orig.sqlstate == "22012"
    finally:
        sa.event.remove(postgres_engine.sync_engine, "before_execute", inject)
    assert injected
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
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 0
        )
        assert await balances(connection, book.book_id) == {}


async def test_posting_and_account_ids_are_independent_between_books(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    other_book = Book(uuid4(), "Other")
    other_accounts = {
        key: Account(key, other_book.book_id, value.name)
        for key, value in accounts.items()
    }
    other_draft = replace(draft, book_id=other_book.book_id)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.register_book(other_book)
        for account in other_accounts.values():
            await adapter.register_account(account)
        first = await adapter.post(draft)
        second = await adapter.post(other_draft)
        assert not first.replayed and not second.replayed
        assert first.posting.book_id != second.posting.book_id
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 2
        )
        for scope in (book.book_id, other_book.book_id):
            assert await balances(connection, scope) == account_deltas(first.posting)


async def test_async_session_post_joins_application_rollback(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with AsyncSession(postgres_engine) as session:
        with pytest.raises(RuntimeError, match="session failure"):
            async with session.begin():
                await session.execute(
                    sa.text("INSERT INTO client_operations VALUES ('session-post')")
                )
                await session.flush()
                await SqlAlchemyBookkeeper(await session.connection()).post(draft)
                raise RuntimeError("session failure")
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
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 0
        )


async def test_same_transaction_replay_allows_more_caller_writes(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        assert not (await adapter.post(draft)).replayed
        assert (await adapter.post(draft)).replayed
        await connection.execute(
            sa.text("INSERT INTO client_operations VALUES ('after-replay')")
        )
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 1
        )
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 1
        )
