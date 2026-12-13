from dataclasses import replace
from datetime import date
from uuid import uuid4

import pytest
import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from contador.bookkeeping import Account, Book
from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper


async def test_registration_commit_reloads_and_scopes(postgres_engine):
    book = Book(uuid4(), "Book")
    second = Book(uuid4(), "Second", currency="EUR", minor_unit_exponent=3)
    account = Account(uuid4(), book.book_id, "Bank")
    shared_id = Account(account.account_id, second.book_id, "Other bank")
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        assert await adapter.register_book(book) == book
        assert await adapter.register_book(book) == book
        assert await adapter.register_book(second) == second
        assert await adapter.register_account(account) == account
        assert await adapter.register_account(account) == account
        assert await adapter.register_account(shared_id) == shared_id
        await connection.execute(
            sa.text("INSERT INTO client_operations VALUES ('commit')")
        )
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        assert await adapter.register_book(book) == book
        assert await adapter.register_account(account) == account
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM contador_books")) == 2
        )
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM contador_accounts"))
            == 2
        )
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 1
        )


async def test_caller_rollback_removes_registration_and_application_row(
    postgres_engine,
):
    book = Book(uuid4(), "Rollback")
    account = Account(uuid4(), book.book_id, "Bank")
    with pytest.raises(RuntimeError, match="caller failure"):
        async with postgres_engine.begin() as connection:
            await connection.execute(
                sa.text("INSERT INTO client_operations VALUES ('rollback')")
            )
            adapter = SqlAlchemyBookkeeper(connection)
            await adapter.register_book(book)
            await adapter.register_account(account)
            raise RuntimeError("caller failure")
    async with postgres_engine.begin() as connection:
        for table in ("contador_books", "contador_accounts", "client_operations"):
            assert (
                await connection.scalar(sa.text(f"SELECT count(*) FROM {table}")) == 0
            )


async def test_definition_conflicts_and_missing_book(postgres_engine):
    book = Book(uuid4(), "Book")
    account = Account(uuid4(), book.book_id, "Bank")
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.register_book(book)
        await adapter.register_account(account)
    for value in (replace(book, name="Changed"), replace(account, name="Changed")):
        with pytest.raises(PersistenceError) as error:
            async with postgres_engine.begin() as connection:
                adapter = SqlAlchemyBookkeeper(connection)
                if isinstance(value, Book):
                    await adapter.register_book(value)
                else:
                    await adapter.register_account(value)
        assert error.value.code == "definition_conflict"
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).register_account(
                replace(account, book_id=uuid4())
            )
    assert error.value.code == "not_found"


async def test_active_read_committed_transaction_required(postgres_engine):
    book = Book(uuid4(), "Book")
    async with postgres_engine.connect() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        with pytest.raises(PersistenceError) as error:
            await adapter.register_book(book)
        assert error.value.code == "invalid_transaction"
        assert not connection.in_transaction()
        await connection.execution_options(isolation_level="SERIALIZABLE")
        with pytest.raises(PersistenceError) as error:
            async with connection.begin():
                await adapter.register_book(book)
        assert error.value.code == "invalid_transaction"
    with pytest.raises(PersistenceError) as error:
        await adapter.register_book(book)
    assert error.value.code == "invalid_transaction"


async def test_autocommit_cannot_masquerade_as_a_caller_transaction(postgres_engine):
    async with postgres_engine.connect() as connection:
        await connection.execution_options(isolation_level="AUTOCOMMIT")
        with pytest.raises(PersistenceError) as error:
            async with connection.begin():
                await SqlAlchemyBookkeeper(connection).register_book(
                    Book(uuid4(), "Rejected")
                )
        assert error.value.code == "invalid_transaction"
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM contador_books")) == 0
        )


async def test_async_session_handoff_keeps_caller_flush_and_rollback(postgres_engine):
    book = Book(uuid4(), "Session")
    async with AsyncSession(postgres_engine) as session:
        with pytest.raises(RuntimeError, match="abort session"):
            async with session.begin():
                await session.execute(
                    sa.text("INSERT INTO client_operations VALUES ('session')")
                )
                await session.flush()
                adapter = SqlAlchemyBookkeeper(await session.connection())
                await adapter.register_book(book)
                raise RuntimeError("abort session")
    async with postgres_engine.begin() as connection:
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM contador_books")) == 0
        )
        assert (
            await connection.scalar(sa.text("SELECT count(*) FROM client_operations"))
            == 0
        )


async def test_schema_constraints_and_single_client_history(
    postgres_engine, client_migration
):
    async with postgres_engine.begin() as connection:
        tables = await connection.run_sync(
            lambda sync: set(sa.inspect(sync).get_table_names())
        )
        assert tables == {
            "alembic_version",
            "client_operations",
            "contador_books",
            "contador_accounts",
            "contador_postings",
            "contador_lines",
        }
        assert (
            await connection.scalar(sa.text("SELECT version_num FROM alembic_version"))
            == "client_contador_v2"
        )
        columns = await connection.run_sync(
            lambda sync: sa.inspect(sync).get_columns("contador_lines")
        )
        amount = next(
            column["type"] for column in columns if column["name"] == "amount_minor"
        )
        assert (amount.precision, amount.scale) == (38, 0)
        foreign_keys = await connection.run_sync(
            lambda sync: sa.inspect(sync).get_foreign_keys("contador_lines")
        )
        assert {tuple(key["constrained_columns"]) for key in foreign_keys} == {
            ("book_id", "posting_id"),
            ("book_id", "account_id"),
        }
        checks = await connection.run_sync(
            lambda sync: sa.inspect(sync).get_check_constraints("contador_lines")
        )
        assert len(checks) == 3


@pytest.mark.parametrize(
    "case", ["currency", "exponent", "totals", "foreign_line", "side", "zero"]
)
async def test_database_constraints_enforce_schema_contract(postgres_engine, case):
    book = Book(uuid4(), "Book")
    account = Account(uuid4(), book.book_id, "Account")
    foreign_account_id = uuid4()
    posting_id = uuid4()
    async with postgres_engine.begin() as connection:
        adapter = SqlAlchemyBookkeeper(connection)
        await adapter.register_book(book)
        await adapter.register_account(account)
        if case == "foreign_line":
            foreign_book = Book(uuid4(), "Foreign")
            await adapter.register_book(foreign_book)
            await adapter.register_account(
                Account(foreign_account_id, foreign_book.book_id, "Foreign account")
            )
        await connection.execute(
            schema.postings.insert().values(
                book_id=book.book_id,
                posting_id=posting_id,
                effective_date=date(2026, 1, 1),
                description="Valid",
                debit_total_minor=1,
                credit_total_minor=1,
            )
        )
    with pytest.raises(sa.exc.IntegrityError):
        async with postgres_engine.begin() as connection:
            if case in ("currency", "exponent"):
                await connection.execute(
                    schema.books.insert().values(
                        book_id=uuid4(),
                        name="Invalid",
                        currency="usd" if case == "currency" else "USD",
                        minor_unit_exponent=7 if case == "exponent" else 2,
                    )
                )
            elif case == "totals":
                await connection.execute(
                    schema.postings.insert().values(
                        book_id=book.book_id,
                        posting_id=uuid4(),
                        effective_date=date(2026, 1, 1),
                        description="Invalid",
                        debit_total_minor=2,
                        credit_total_minor=1,
                    )
                )
            else:
                await connection.execute(
                    schema.lines.insert().values(
                        book_id=book.book_id,
                        posting_id=posting_id,
                        line_no=0,
                        account_id=(
                            foreign_account_id
                            if case == "foreign_line"
                            else account.account_id
                        ),
                        side="bad" if case == "side" else "debit",
                        amount_minor=0 if case == "zero" else 1,
                    )
                )
