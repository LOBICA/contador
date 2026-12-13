from uuid import uuid4

import pytest
import sqlalchemy as sa
from alembic import command
from test_posting import prepared

from contador.bookkeeping import validate_posting
from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.migrations import v2
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper


def downgrade_to_v1(connection, config):
    config.attributes["connection"] = connection
    command.downgrade(config, "client_contador_v1")


async def insert_provenance(
    connection, posting, *, kind, related=None, reference=None, posting_id=None
):
    identity = posting_id or posting.posting_id
    await connection.execute(
        schema.postings.insert().values(
            book_id=posting.book_id,
            posting_id=identity,
            effective_date=posting.effective_date,
            description=posting.description,
            reference=reference,
            debit_total_minor=posting.debit_total_minor,
            credit_total_minor=posting.credit_total_minor,
            kind=kind,
            related_posting_id=related,
        )
    )
    await connection.execute(
        schema.lines.insert(),
        [
            {
                "book_id": posting.book_id,
                "posting_id": identity,
                "line_no": index,
                "account_id": line.account_id,
                "side": line.side,
                "amount_minor": line.amount_minor,
            }
            for index, line in enumerate(posting.lines)
        ],
    )


@pytest.mark.parametrize("kind", ["opening", "adjustment"])
async def test_downgrade_refuses_to_lose_provenance(
    postgres_engine, client_migration, kind
):
    book, accounts, draft = await prepared(postgres_engine)
    posting = validate_posting(book, accounts, draft)
    async with postgres_engine.begin() as connection:
        original = await SqlAlchemyBookkeeper(connection).post(draft)
        related = draft.posting_id if kind == "adjustment" else None
        await insert_provenance(
            connection,
            posting,
            kind=kind,
            related=related,
            reference="source-batch",
            posting_id=uuid4(),
        )
        snapshot = (
            (
                await connection.execute(
                    sa.select(schema.postings).order_by(schema.postings.c.posting_id)
                )
            )
            .mappings()
            .all()
        )
    with pytest.raises(RuntimeError, match="provenance"):
        async with postgres_engine.begin() as connection:
            await connection.run_sync(downgrade_to_v1, client_migration)
    async with postgres_engine.begin() as connection:
        current = (
            (
                await connection.execute(
                    sa.select(schema.postings).order_by(schema.postings.c.posting_id)
                )
            )
            .mappings()
            .all()
        )
        assert current == snapshot
        assert (
            await SqlAlchemyBookkeeper(connection).get_posting(
                book.book_id, draft.posting_id
            )
        ).posting == original.posting


@pytest.mark.parametrize(
    "case", ["missing_reference", "self_link", "foreign_link", "standard_link"]
)
async def test_provenance_database_checks(postgres_engine, case):
    book, accounts, draft = await prepared(postgres_engine)
    posting = validate_posting(book, accounts, draft)
    related = uuid4()
    if case == "foreign_link":
        other_book, other_accounts, other_draft = await prepared(postgres_engine)
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).post(other_draft)
        related = other_draft.posting_id
    elif case == "self_link":
        related = posting.posting_id
    kind = (
        "opening"
        if case == "missing_reference"
        else "standard" if case == "standard_link" else "adjustment"
    )
    with pytest.raises(sa.exc.IntegrityError):
        async with postgres_engine.begin() as connection:
            await insert_provenance(
                connection,
                posting,
                kind=kind,
                related=None if kind == "opening" else related,
            )


async def test_reversal_unique_index_and_query_indexes(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        original = (await SqlAlchemyBookkeeper(connection).post(draft)).posting
        await insert_provenance(
            connection,
            original,
            kind="reversal",
            related=draft.posting_id,
            posting_id=uuid4(),
        )
    with pytest.raises(sa.exc.IntegrityError) as error:
        async with postgres_engine.begin() as connection:
            await insert_provenance(
                connection,
                original,
                kind="reversal",
                related=draft.posting_id,
                posting_id=uuid4(),
            )
    assert error.value.orig.diag.constraint_name == v2.REVERSAL_INDEX
    async with postgres_engine.begin() as connection:
        indexes = await connection.run_sync(
            lambda sync: sa.inspect(sync).get_indexes("contador_postings")
        )
        by_name = {index["name"]: index for index in indexes}
        assert by_name[v2.REVERSAL_INDEX]["unique"]
        assert by_name["contador_postings_effective"]["column_names"] == [
            "book_id",
            "effective_date",
            "posting_id",
        ]


async def test_standard_replay_cannot_reuse_opening_provenance(postgres_engine):
    book, accounts, draft = await prepared(postgres_engine)
    async with postgres_engine.begin() as connection:
        await insert_provenance(
            connection,
            validate_posting(book, accounts, draft),
            kind="opening",
            reference=draft.reference,
        )
        stored = await SqlAlchemyBookkeeper(connection).get_posting(
            book.book_id, draft.posting_id
        )
        assert stored.kind == "opening"
    with pytest.raises(PersistenceError) as error:
        async with postgres_engine.begin() as connection:
            await SqlAlchemyBookkeeper(connection).post(draft)
    assert error.value.code == "idempotency_conflict"
