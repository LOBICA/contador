"""Verify installed postgres migration/posting in the owned disposable database."""

import asyncio
import io
import os
import runpy
import sys
import tempfile
from datetime import date
from decimal import Decimal
from importlib.metadata import distribution
from pathlib import Path
from uuid import uuid4

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.ext.asyncio import create_async_engine

from contador.bookkeeping import Account, Book, PostingDraft, PostingLine
from contador.persistence import schema
from contador.persistence.migrations import v1, v2
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper


def migrate(connection, config, target):
    """Run the installed helper through an application-owned revision and connection."""
    config.attributes["connection"] = connection
    if target != "base":
        command.upgrade(config, target)
    else:
        command.downgrade(config, "base")


async def check() -> None:
    """Prove installed schema resources, real transaction participation and replay."""
    assert Path(v1.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    assert Path(v2.__file__).resolve().is_relative_to(Path(sys.prefix).resolve())
    example = distribution("contador").locate_file("examples/contador_schema_v1.py")
    assert Path(example).resolve().is_relative_to(Path(sys.prefix).resolve())
    output = io.StringIO()
    context = MigrationContext.configure(
        dialect_name="postgresql", opts={"as_sql": True, "output_buffer": output}
    )
    with Operations.context(context):
        v1.upgrade()
        v1.downgrade()
    assert output.getvalue().count("CREATE TABLE") == 4
    assert output.getvalue().count("DROP TABLE") == 4

    engine = create_async_engine(
        os.environ["CONTADOR_TEST_DATABASE_URL"],
        isolation_level="READ COMMITTED",
        connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
    )
    migrated = False
    try:
        with tempfile.TemporaryDirectory(
            prefix="contador-installed-migration-"
        ) as directory:
            root = Path(directory)
            (root / "versions").mkdir()
            (root / "versions/client_v1.py").write_text(Path(example).read_text())
            next_example = distribution("contador").locate_file(
                "examples/contador_schema_v2.py"
            )
            (root / "versions/client_v2.py").write_text(Path(next_example).read_text())
            (root / "env.py").write_text(
                "from alembic import context\n"
                "connection = context.config.attributes['connection']\n"
                "context.configure(connection=connection)\n"
                "with context.begin_transaction():\n"
                "    context.run_migrations()\n"
            )
            config = Config()
            config.set_main_option("script_location", str(root))
            try:
                async with engine.begin() as connection:
                    version = await connection.scalar(
                        sa.text("SHOW server_version_num")
                    )
                    assert 160000 <= int(version) < 170000
                    names = await connection.run_sync(
                        lambda sync: set(sa.inspect(sync).get_table_names())
                    )
                    assert names <= {"alembic_version"}, names
                    await connection.run_sync(migrate, config, "client_contador_v1")
                migrated = True
                book = Book(uuid4(), "Installed postgres")
                bank = Account(uuid4(), book.book_id, "Bank")
                income = Account(uuid4(), book.book_id, "Income")
                legacy_id = uuid4()
                async with engine.begin() as connection:
                    adapter = SqlAlchemyBookkeeper(connection)
                    await adapter.register_book(book)
                    await adapter.register_account(bank)
                    await adapter.register_account(income)
                    await connection.execute(
                        v1.postings.insert().values(
                            book_id=book.book_id,
                            posting_id=legacy_id,
                            effective_date=date(2026, 1, 1),
                            description="Legacy",
                            debit_total_minor=700,
                            credit_total_minor=700,
                        )
                    )
                    await connection.execute(
                        v1.lines.insert(),
                        [
                            {
                                "book_id": book.book_id,
                                "posting_id": legacy_id,
                                "line_no": index,
                                "account_id": account.account_id,
                                "side": side,
                                "amount_minor": 700,
                            }
                            for index, (account, side) in enumerate(
                                ((bank, "debit"), (income, "credit"))
                            )
                        ],
                    )
                    await connection.run_sync(migrate, config, "head")
                draft = PostingDraft(
                    uuid4(),
                    book.book_id,
                    date(2026, 1, 2),
                    "Installed posting",
                    (
                        PostingLine(bank.account_id, "debit", Decimal("1234.56")),
                        PostingLine(income.account_id, "credit", Decimal("1234.56")),
                    ),
                )
                async with engine.begin() as connection:
                    await connection.execute(
                        sa.text(
                            "CREATE TABLE installed_client_operations "
                            "(id TEXT PRIMARY KEY)"
                        )
                    )
                    await connection.execute(
                        sa.text(
                            "INSERT INTO installed_client_operations "
                            "VALUES ('installed')"
                        )
                    )
                    adapter = SqlAlchemyBookkeeper(connection)
                    await adapter.register_book(book)
                    await adapter.register_account(bank)
                    await adapter.register_account(income)
                    first = await adapter.post(draft)
                    assert not first.replayed
                async with engine.begin() as connection:
                    second = await SqlAlchemyBookkeeper(connection).post(draft)
                    assert second.replayed and first.posting == second.posting
                    assert second.posting.debit_total_minor == 123456
                    assert (
                        await connection.scalar(
                            sa.select(sa.func.count()).select_from(schema.lines)
                        )
                        == 4
                    )
                    adapter = SqlAlchemyBookkeeper(connection)
                    legacy = await adapter.get_posting(book.book_id, legacy_id)
                    assert legacy.recorded_at is None and legacy.kind == "standard"
                    assert legacy.related_posting_id is None
                    assert legacy.posting.debit_total_minor == 700
                    assert (
                        await adapter.get_posting(book.book_id, draft.posting_id)
                    ).recorded_at.utcoffset() is not None
                    assert (
                        await adapter.balance(book.book_id, bank.account_id)
                    ).balance_minor == 124156
                    assert (
                        len(
                            (
                                await adapter.ledger(
                                    book.book_id, through_date=date(2026, 1, 1)
                                )
                            ).items
                        )
                        == 2
                    )
                    assert (
                        await connection.scalar(
                            sa.text("SELECT count(*) FROM installed_client_operations")
                        )
                        == 1
                    )
                    client_example = Path(
                        distribution("contador").locate_file(
                            "examples/linked_ledger.py"
                        )
                    ).resolve()
                    assert client_example.is_relative_to(Path(sys.prefix).resolve())
                    await runpy.run_path(str(client_example))["run_example"](connection)
                try:
                    async with engine.begin() as connection:
                        await connection.run_sync(migrate, config, "base")
                except RuntimeError as error:
                    assert "provenance" in str(error)
                else:
                    raise AssertionError("Installed downgrade lost linked provenance")
            finally:
                if migrated:
                    async with engine.begin() as connection:
                        # Only the runner-owned disposable database is cleared.
                        # Runtime APIs never mutate or delete financial history.
                        await connection.execute(schema.lines.delete())
                        await connection.execute(schema.postings.delete())
                        await connection.execute(
                            sa.text("DROP TABLE IF EXISTS installed_client_operations")
                        )
                        await connection.run_sync(migrate, config, "base")
                        names = await connection.run_sync(
                            lambda sync: set(sa.inspect(sync).get_table_names())
                        )
                        assert names == {"alembic_version"}, names
    finally:
        await engine.dispose()
    print("Installed postgres migration, linked client example and replay smoke passed")


if __name__ == "__main__":
    asyncio.run(asyncio.wait_for(check(), timeout=25))
