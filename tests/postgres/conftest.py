"""Explicit application-owned Alembic history in a disposable PostgreSQL16 database."""

import os
from pathlib import Path

import pytest
import pytest_asyncio
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from sqlalchemy.ext.asyncio import create_async_engine


@pytest.fixture
def client_migration(tmp_path):
    root = tmp_path / "client_migrations"
    (root / "versions").mkdir(parents=True)
    (root / "env.py").write_text(
        "from alembic import context\n"
        "context.configure(connection=context.config.attributes['connection'])\n"
        "with context.begin_transaction():\n"
        "    context.run_migrations()\n"
    )
    example = Path(__file__).resolve().parents[2] / "examples/contador_schema_v1.py"
    (root / "versions/client_v1.py").write_text(example.read_text())
    (root / "versions/client_v2.py").write_text(
        example.with_name("contador_schema_v2.py").read_text()
    )
    config = Config()
    config.set_main_option("script_location", str(root))
    return config


def migrate(connection, config, direction):
    config.attributes["connection"] = connection
    if direction == "up":
        command.upgrade(config, "head")
    else:
        command.downgrade(config, "base")


@pytest_asyncio.fixture
async def postgres_engine(client_migration):
    url = os.environ.get("CONTADOR_TEST_DATABASE_URL")
    if not url:
        pytest.fail("Use make test-postgres to provide its disposable database")
    engine = create_async_engine(
        url,
        isolation_level="READ COMMITTED",
        connect_args={
            "connect_timeout": 5,
            "options": "-c statement_timeout=5000 -c lock_timeout=5000",
        },
    )
    try:
        async with engine.begin() as connection:
            version = await connection.scalar(sa.text("SHOW server_version_num"))
            assert 160000 <= int(version) < 170000
            await connection.run_sync(migrate, client_migration, "up")
            await connection.execute(
                sa.text("CREATE TABLE client_operations (id TEXT PRIMARY KEY)")
            )
        yield engine
    finally:
        async with engine.begin() as connection:
            # Remove only owned disposable test records before the guarded
            # downgrade. Production exposes no financial edit/delete API.
            await connection.execute(sa.text("DELETE FROM contador_lines"))
            await connection.execute(sa.text("DELETE FROM contador_postings"))
            await connection.run_sync(migrate, client_migration, "down")
            assert await connection.scalar(
                sa.text("SELECT to_regclass('client_operations')")
            )
            await connection.execute(sa.text("DROP TABLE client_operations"))
        await engine.dispose()
