"""Persist immutable definitions using the caller's live PostgreSQL transaction."""

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncConnection

from contador.bookkeeping import Account, Book, BookkeepingError
from contador.persistence import schema
from contador.persistence.errors import PersistenceError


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
