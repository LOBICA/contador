"""Persist immutable journals using the caller's live PostgreSQL transaction."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from contador.bookkeeping import (
    Account,
    Book,
    BookkeepingError,
    PostingDraft,
    ValidatedLine,
    ValidatedPosting,
    validate_posting,
)
from contador.persistence import schema
from contador.persistence.errors import PersistenceError

_MAX_MINOR = 10**38 - 1


@dataclass(frozen=True, slots=True)
class PostingResult:
    """Return journal content written in the caller transaction, before settlement."""

    posting: ValidatedPosting
    replayed: bool


class SqlAlchemyBookkeeper:
    """Own persistence statements while the caller owns connection and settlement.

    Construction performs no I/O. Methods require a supplied live READ COMMITTED
    PostgreSQL transaction. Any error must escape the caller's encompassing
    transaction so its partial application and bookkeeping work roll back.
    """

    def __init__(self, connection: AsyncConnection):
        self._connection = connection

    async def _require_transaction(self) -> None:
        connection = self._connection
        if (
            not isinstance(connection, AsyncConnection)
            or connection.sync_connection is None
            or connection.closed
            or connection.invalidated
        ):
            raise PersistenceError(
                "invalid_transaction", "A live caller connection is required."
            )
        transaction = connection.get_transaction()
        if (
            transaction is None
            or not transaction.is_active
            or connection.dialect.name != "postgresql"
        ):
            raise PersistenceError(
                "invalid_transaction",
                "An active PostgreSQL caller transaction is required.",
            )
        if await connection.get_isolation_level() != "READ COMMITTED":
            raise PersistenceError(
                "invalid_transaction", "READ COMMITTED isolation is required."
            )
        # Inspect the driver already held by this connection. SQLAlchemy's
        # isolation-level getter alone does not establish transactional writes.
        raw = await connection.get_raw_connection()
        if raw.driver_connection.autocommit:
            raise PersistenceError(
                "invalid_transaction", "Autocommit connections are unsupported."
            )

    async def register_book(self, book: Book) -> Book:
        """Insert an immutable definition or return its identical registered value."""
        await self._require_transaction()
        if not isinstance(book, Book):
            raise BookkeepingError("invalid_book", "Book must be a Book instance.")
        Book.__post_init__(book)
        await self._connection.execute(
            insert(schema.books)
            .values(
                book_id=book.book_id,
                name=book.name,
                currency=book.currency,
                minor_unit_exponent=book.minor_unit_exponent,
            )
            .on_conflict_do_nothing(index_elements=[schema.books.c.book_id])
        )
        row = (
            (
                await self._connection.execute(
                    select(schema.books).where(schema.books.c.book_id == book.book_id)
                )
            )
            .mappings()
            .one()
        )
        registered = Book(**row)
        if registered != book:
            raise PersistenceError(
                "definition_conflict", "Book identity has another definition."
            )
        return registered

    async def register_account(self, account: Account) -> Account:
        """Register an immutable same-book account without changing caller state."""
        await self._require_transaction()
        if not isinstance(account, Account):
            raise BookkeepingError(
                "invalid_account", "Account must be an Account instance."
            )
        Account.__post_init__(account)
        found = await self._connection.scalar(
            select(schema.books.c.book_id).where(
                schema.books.c.book_id == account.book_id
            )
        )
        if found is None:
            raise PersistenceError("not_found", "Book is not registered.")
        await self._connection.execute(
            insert(schema.accounts)
            .values(
                book_id=account.book_id,
                account_id=account.account_id,
                name=account.name,
            )
            .on_conflict_do_nothing(
                index_elements=[schema.accounts.c.book_id, schema.accounts.c.account_id]
            )
        )
        row = (
            (
                await self._connection.execute(
                    select(schema.accounts).where(
                        schema.accounts.c.book_id == account.book_id,
                        schema.accounts.c.account_id == account.account_id,
                    )
                )
            )
            .mappings()
            .one()
        )
        registered = Account(**row)
        if registered != account:
            raise PersistenceError(
                "definition_conflict", "Account identity has another definition."
            )
        return registered

    async def post(self, draft: PostingDraft) -> PostingResult:
        """Validate, claim and write one complete journal or compare canonical replay.

        The native unique claim waits for conflicting uncommitted callers. A
        losing claim reads fresh READ COMMITTED statements after that wait.
        All writes and any failure remain inside the supplied caller transaction.
        """
        await self._require_transaction()
        if not isinstance(draft, PostingDraft):
            raise BookkeepingError("invalid_posting", "Expected a PostingDraft.")
        PostingDraft.__post_init__(draft)
        row = (
            (
                await self._connection.execute(
                    select(schema.books).where(schema.books.c.book_id == draft.book_id)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise PersistenceError("not_found", "Book is not registered.")
        book = Book(**row)
        rows = (
            await self._connection.execute(
                select(schema.accounts).where(schema.accounts.c.book_id == book.book_id)
            )
        ).mappings()
        accounts = {row["account_id"]: Account(**row) for row in rows}
        posting = validate_posting(book, accounts, draft)
        if (
            posting.debit_total_minor > _MAX_MINOR
            or posting.credit_total_minor > _MAX_MINOR
            or any(line.amount_minor > _MAX_MINOR for line in posting.lines)
        ):
            raise PersistenceError(
                "storage_limit", "Journal exceeds 38 integer digits."
            )
        claimed = (
            await self._connection.execute(
                insert(schema.postings)
                .values(
                    book_id=posting.book_id,
                    posting_id=posting.posting_id,
                    effective_date=posting.effective_date,
                    description=posting.description,
                    reference=posting.reference,
                    debit_total_minor=posting.debit_total_minor,
                    credit_total_minor=posting.credit_total_minor,
                )
                .on_conflict_do_nothing(
                    index_elements=[
                        schema.postings.c.book_id,
                        schema.postings.c.posting_id,
                    ]
                )
                .returning(schema.postings.c.posting_id)
            )
        ).scalar_one_or_none()
        if claimed is not None:
            await self._connection.execute(
                schema.lines.insert(),
                [
                    {
                        "book_id": posting.book_id,
                        "posting_id": posting.posting_id,
                        "line_no": index,
                        "account_id": line.account_id,
                        "side": line.side,
                        "amount_minor": line.amount_minor,
                    }
                    for index, line in enumerate(posting.lines)
                ],
            )
            return PostingResult(posting, replayed=False)
        registered = await self._reload_posting(book, posting.posting_id)
        if registered != posting:
            raise PersistenceError(
                "idempotency_conflict",
                "Posting identity has different canonical content.",
            )
        return PostingResult(registered, replayed=True)

    async def _reload_posting(self, book: Book, posting_id: UUID) -> ValidatedPosting:
        """Read the claimed immutable journal using fresh, book-scoped statements."""
        row = (
            (
                await self._connection.execute(
                    select(schema.postings).where(
                        schema.postings.c.book_id == book.book_id,
                        schema.postings.c.posting_id == posting_id,
                    )
                )
            )
            .mappings()
            .one()
        )
        rows = (
            await self._connection.execute(
                select(schema.lines)
                .where(
                    schema.lines.c.book_id == book.book_id,
                    schema.lines.c.posting_id == posting_id,
                )
                .order_by(schema.lines.c.line_no)
            )
        ).mappings()
        lines = tuple(
            ValidatedLine(line["account_id"], line["side"], int(line["amount_minor"]))
            for line in rows
        )
        return ValidatedPosting(
            posting_id=row["posting_id"],
            book_id=row["book_id"],
            effective_date=row["effective_date"],
            description=row["description"],
            reference=row["reference"],
            currency=book.currency,
            minor_unit_exponent=book.minor_unit_exponent,
            lines=lines,
            debit_total_minor=int(row["debit_total_minor"]),
            credit_total_minor=int(row["credit_total_minor"]),
        )
