import asyncio
from datetime import date
from uuid import uuid4

import pytest
import sqlalchemy as sa
from test_posting import prepared

from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.sqlalchemy import PostingResult, SqlAlchemyBookkeeper


@pytest.mark.parametrize("case", ["same_id", "different_ids", "winner_rollback"])
async def test_concurrent_full_reversal_unique_claim(postgres_engine, case):
    book, accounts, draft = await prepared(postgres_engine, "40")
    async with postgres_engine.begin() as connection:
        await SqlAlchemyBookkeeper(connection).post(draft)
        original = await SqlAlchemyBookkeeper(connection).get_posting(
            book.book_id, draft.posting_id
        )
    first_id = uuid4()
    second_id = first_id if case == "same_id" else uuid4()
    posted, ready, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    pids = {}

    class RollbackWinner(Exception):
        pass

    async def reverse(connection, identity):
        return await SqlAlchemyBookkeeper(connection).reverse(
            book.book_id,
            draft.posting_id,
            posting_id=identity,
            effective_date=date(2026, 1, 4),
            description="Reverse receipt",
            reference="reason",
        )

    async def winner():
        try:
            async with postgres_engine.begin() as connection:
                pids["winner"] = await connection.scalar(
                    sa.text("SELECT pg_backend_pid()")
                )
                await connection.execute(
                    sa.text("INSERT INTO client_operations VALUES ('winner')")
                )
                result = await reverse(connection, first_id)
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
                await connection.execute(
                    sa.text("INSERT INTO client_operations VALUES ('contender')")
                )
                ready.set()
                result = await reverse(connection, second_id)
            return result
        except PersistenceError as error:
            return error

    async def observe_wait():
        async with postgres_engine.begin() as observer:
            for _ in range(50):
                blockers = await observer.scalar(
                    sa.text("SELECT pg_blocking_pids(:pid)"), {"pid": pids["contender"]}
                )
                if pids["winner"] in blockers:
                    return
                await asyncio.sleep(0.02)
        raise AssertionError("Reversal contender never waited for native uniqueness")

    tasks = [asyncio.create_task(winner()), asyncio.create_task(contender())]
    try:
        await asyncio.wait_for(ready.wait(), timeout=5)
        assert pids["winner"] != pids["contender"]
        await asyncio.wait_for(observe_wait(), timeout=3)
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
    assert not first.replayed
    if case == "different_ids":
        assert isinstance(second, PersistenceError)
        assert second.code == "already_reversed"
    else:
        assert isinstance(second, PostingResult)
        assert second.replayed is (case == "same_id")
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        assert await adapter.get_posting(book.book_id, draft.posting_id) == original
        assert (
            await adapter.balance(book.book_id, next(iter(accounts)))
        ).balance_minor == 0
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.postings)
            )
            == 2
        )
        assert (
            await connection.scalar(
                sa.select(sa.func.count()).select_from(schema.lines)
            )
            == 4
        )
        assert await connection.scalar(
            sa.text("SELECT count(*) FROM client_operations")
        ) == (2 if case == "same_id" else 1)


async def test_already_reversed_requires_caller_outer_rollback(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.post(draft)
        await adapter.reverse(
            book.book_id,
            draft.posting_id,
            posting_id=uuid4(),
            effective_date=date(2026, 1, 4),
            description="First reversal",
        )
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            await connection.execute(
                sa.text("INSERT INTO client_operations VALUES ('must-roll-back')")
            )
            try:
                await SqlAlchemyBookkeeper(connection).reverse(
                    book.book_id,
                    draft.posting_id,
                    posting_id=uuid4(),
                    effective_date=date(2026, 1, 5),
                    description="Second reversal",
                )
            except PersistenceError:
                with pytest.raises(sa.exc.DBAPIError) as poisoned:
                    await connection.execute(sa.text("SELECT 1"))
                assert poisoned.value.orig.sqlstate == "25P02"
                raise
    assert error.value.code == "already_reversed"
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 0
        )


async def test_unrelated_unique_violation_propagates_unchanged(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        await SqlAlchemyBookkeeper(connection).post(draft)
        await connection.execute(
            sa.text("INSERT INTO client_operations VALUES ('existing')")
        )
    observed = []

    def fail(connection, statement, multiparams, params, options):
        if (
            isinstance(statement, sa.sql.dml.Insert)
            and statement.table.name == "contador_postings"
        ):
            try:
                connection.execute(
                    sa.text("INSERT INTO client_operations VALUES ('existing')")
                )
            except sa.exc.IntegrityError as error:
                observed.append(error)
                raise

    sa.event.listen(postgres_engine.sync_engine, "before_execute", fail)
    try:
        with pytest.raises(sa.exc.IntegrityError) as error:
            async with postgres_engine.begin() as connection:
                await SqlAlchemyBookkeeper(connection).reverse(
                    book.book_id,
                    draft.posting_id,
                    posting_id=uuid4(),
                    effective_date=date(2026, 1, 4),
                    description="Reverse",
                )
        assert error.value is observed[0]
        assert error.value.orig.diag.constraint_name == "client_operations_pkey"
    finally:
        sa.event.remove(postgres_engine.sync_engine, "before_execute", fail)
