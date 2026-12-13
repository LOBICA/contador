"""Own scoped journal writes and reads on the caller's PostgreSQL transaction."""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from uuid import UUID

from sqlalchemy import case, func, select, tuple_
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncConnection

from contador.bookkeeping import (
    Account,
    Book,
    BookkeepingError,
    PostingDraft,
    PostingLine,
    ValidatedLine,
    ValidatedPosting,
    validate_posting,
)
from contador.persistence import schema
from contador.persistence.errors import PersistenceError
from contador.persistence.ledger import (
    AccountBalance,
    LedgerCursor,
    LedgerEntry,
    LedgerPage,
    PostingKind,
    StoredPosting,
)
from contador.persistence.migrations.v2 import REVERSAL_INDEX

_MAX_MINOR = 10**38 - 1


def _query_uuid(value) -> None:
    if not isinstance(value, UUID):
        raise PersistenceError("invalid_query", "Query identities must be UUIDs.")


def _query_date(value) -> None:
    if value is not None and type(value) is not date:
        raise PersistenceError("invalid_query", "Query dates must be dates or None.")


def _line_join():
    return schema.lines.join(
        schema.postings,
        (schema.lines.c.book_id == schema.postings.c.book_id)
        & (schema.lines.c.posting_id == schema.postings.c.posting_id),
    )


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
        """Write or replay standard instructions in the caller's transaction."""
        return await self._post(draft, kind="standard")

    async def post_opening(self, draft: PostingDraft) -> PostingResult:
        """Write a caller-identified opening with an explicit source/batch reference."""
        return await self._post(draft, kind="opening")

    async def post_adjustment(
        self, original_posting_id: UUID, draft: PostingDraft
    ) -> PostingResult:
        """Add caller-chosen balanced instructions linked to an existing posting."""
        return await self._post(draft, kind="adjustment", related=original_posting_id)

    async def reverse(
        self,
        book_id: UUID,
        original_posting_id: UUID,
        *,
        posting_id: UUID,
        effective_date: date,
        description: str,
        reference: str | None = None
    ) -> PostingResult:
        """Add exact opposite lines with caller-selected identity, date and reason."""
        await self._require_transaction()
        if not isinstance(book_id, UUID):
            raise BookkeepingError("invalid_book", "Book identity must be a UUID.")
        if (
            not isinstance(original_posting_id, UUID)
            or original_posting_id == posting_id
        ):
            raise PersistenceError(
                "invalid_link", "Original must be another same-book posting."
            )
        book = await self._load_book(book_id)
        original = await self._linked_original(book, original_posting_id)
        lines = tuple(
            PostingLine(
                line.account_id,
                "credit" if line.side == "debit" else "debit",
                Decimal(
                    (
                        0,
                        tuple(int(digit) for digit in str(line.amount_minor)),
                        -book.minor_unit_exponent,
                    )
                ),
            )
            for line in original.posting.lines
        )
        draft = PostingDraft(
            posting_id, book_id, effective_date, description, lines, reference
        )
        return await self._post(draft, kind="reversal", related=original_posting_id)

    async def _linked_original(self, book: Book, posting_id: UUID) -> StoredPosting:
        try:
            return await self._read_posting(book, posting_id)
        except PersistenceError as error:
            if error.code == "not_found":
                raise PersistenceError(
                    "invalid_link", "Original is not registered in this book."
                ) from None
            raise

    async def _post(
        self, draft: PostingDraft, *, kind: PostingKind, related: UUID | None = None
    ) -> PostingResult:
        """Validate, claim and write one complete journal or compare canonical replay.

        The native unique claim waits for conflicting uncommitted callers. A
        losing claim reads fresh READ COMMITTED statements after that wait.
        All writes and any failure remain inside the supplied caller transaction.
        """
        await self._require_transaction()
        if not isinstance(draft, PostingDraft):
            raise BookkeepingError("invalid_posting", "Expected a PostingDraft.")
        PostingDraft.__post_init__(draft)
        if kind == "opening" and (not draft.reference or not draft.reference.strip()):
            raise BookkeepingError(
                "invalid_posting", "Opening requires a nonblank source reference."
            )
        if kind in ("adjustment", "reversal") and (
            not isinstance(related, UUID) or related == draft.posting_id
        ):
            raise PersistenceError(
                "invalid_link", "Original must be another same-book posting."
            )
        book = await self._load_book(draft.book_id)
        if related is not None:
            await self._linked_original(book, related)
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
        claim = (
            insert(schema.postings)
            .values(
                book_id=posting.book_id,
                posting_id=posting.posting_id,
                effective_date=posting.effective_date,
                description=posting.description,
                reference=posting.reference,
                debit_total_minor=posting.debit_total_minor,
                credit_total_minor=posting.credit_total_minor,
                kind=kind,
                related_posting_id=related,
            )
            .on_conflict_do_nothing(
                index_elements=[
                    schema.postings.c.book_id,
                    schema.postings.c.posting_id,
                ]
            )
            .returning(schema.postings.c.posting_id)
        )
        try:
            claimed = (await self._connection.execute(claim)).scalar_one_or_none()
        except IntegrityError as error:
            if (
                kind == "reversal"
                and getattr(error.orig, "sqlstate", None) == "23505"
                and getattr(getattr(error.orig, "diag", None), "constraint_name", None)
                == REVERSAL_INDEX
            ):
                # The PostgreSQL transaction is aborted. Do not query/recover it
                # or return success. The caller must roll back its outer context.
                raise PersistenceError(
                    "already_reversed", "Original already has a full reversal."
                ) from error
            raise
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
        stored = await self._read_posting(book, posting.posting_id)
        if (
            stored.posting != posting
            or stored.kind != kind
            or stored.related_posting_id != related
        ):
            raise PersistenceError(
                "idempotency_conflict",
                "Posting identity has different canonical content.",
            )
        return PostingResult(stored.posting, replayed=True)

    async def _read_posting(self, book: Book, posting_id: UUID) -> StoredPosting:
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
            .one_or_none()
        )
        if row is None:
            raise PersistenceError(
                "not_found", "Posting is not registered in this book."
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
        posting = ValidatedPosting(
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
        return StoredPosting(
            posting, row["kind"], row["related_posting_id"], row["recorded_at"]
        )

    async def _load_book(self, book_id: UUID) -> Book:
        row = (
            (
                await self._connection.execute(
                    select(schema.books).where(schema.books.c.book_id == book_id)
                )
            )
            .mappings()
            .one_or_none()
        )
        if row is None:
            raise PersistenceError("not_found", "Book is not registered.")
        return Book(**row)

    async def _require_account(self, book_id: UUID, account_id: UUID) -> None:
        found = await self._connection.scalar(
            select(schema.accounts.c.account_id).where(
                schema.accounts.c.book_id == book_id,
                schema.accounts.c.account_id == account_id,
            )
        )
        if found is None:
            raise PersistenceError(
                "not_found", "Account is not registered in this book."
            )

    async def get_posting(self, book_id: UUID, posting_id: UUID) -> StoredPosting:
        """Read a scoped journal with provenance and unknown legacy recording time."""
        await self._require_transaction()
        _query_uuid(book_id)
        _query_uuid(posting_id)
        return await self._read_posting(await self._load_book(book_id), posting_id)

    async def balance(
        self, book_id: UUID, account_id: UUID, *, as_of: date | None = None
    ) -> AccountBalance:
        """Sum exact visible lines through an inclusive financial effective date."""
        await self._require_transaction()
        _query_uuid(book_id)
        _query_uuid(account_id)
        _query_date(as_of)
        book = await self._load_book(book_id)
        await self._require_account(book_id, account_id)
        statement = (
            select(
                func.coalesce(
                    func.sum(
                        case(
                            (
                                schema.lines.c.side == "debit",
                                schema.lines.c.amount_minor,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
                func.coalesce(
                    func.sum(
                        case(
                            (
                                schema.lines.c.side == "credit",
                                schema.lines.c.amount_minor,
                            ),
                            else_=0,
                        )
                    ),
                    0,
                ),
            )
            .select_from(_line_join())
            .where(
                schema.lines.c.book_id == book_id,
                schema.lines.c.account_id == account_id,
            )
        )
        if as_of is not None:
            statement = statement.where(schema.postings.c.effective_date <= as_of)
        row = (await self._connection.execute(statement)).one()
        debit, credit = int(row[0]), int(row[1])
        return AccountBalance(
            book_id,
            account_id,
            book.currency,
            book.minor_unit_exponent,
            debit,
            credit,
            debit - credit,
            as_of,
        )

    async def ledger(
        self,
        book_id: UUID,
        *,
        account_id: UUID | None = None,
        from_date: date | None = None,
        through_date: date | None = None,
        limit: int = 100,
        cursor: LedgerCursor | None = None
    ) -> LedgerPage:
        """Read limit+1 ordered rows using a filter-bound effective-date keyset."""
        await self._require_transaction()
        _query_uuid(book_id)
        if account_id is not None:
            _query_uuid(account_id)
        _query_date(from_date)
        _query_date(through_date)
        if type(limit) is not int or not 1 <= limit <= 200:
            raise PersistenceError(
                "invalid_query", "Ledger limit must be 1 through 200."
            )
        if (
            from_date is not None
            and through_date is not None
            and from_date > through_date
        ):
            raise PersistenceError("invalid_query", "Ledger date range is reversed.")
        if cursor is not None:
            if not isinstance(cursor, LedgerCursor) or (
                cursor.book_id,
                cursor.account_id,
                cursor.from_date,
                cursor.through_date,
            ) != (book_id, account_id, from_date, through_date):
                raise PersistenceError(
                    "invalid_query", "Cursor filters do not match this query."
                )
            _query_uuid(cursor.posting_id)
            if (
                type(cursor.effective_date) is not date
                or type(cursor.line_no) is not int
                or not 0 <= cursor.line_no <= 2**31 - 1
            ):
                raise PersistenceError(
                    "invalid_query", "Invalid ledger cursor position."
                )
            if (from_date is not None and cursor.effective_date < from_date) or (
                through_date is not None and cursor.effective_date > through_date
            ):
                raise PersistenceError(
                    "invalid_query", "Cursor position is outside its date range."
                )
        await self._load_book(book_id)
        if account_id is not None:
            await self._require_account(book_id, account_id)
        statement = (
            select(
                schema.lines,
                schema.postings.c.effective_date,
                schema.postings.c.description,
                schema.postings.c.reference,
                schema.postings.c.kind,
                schema.postings.c.related_posting_id,
                schema.postings.c.recorded_at,
            )
            .select_from(_line_join())
            .where(schema.lines.c.book_id == book_id)
        )
        if account_id is not None:
            statement = statement.where(schema.lines.c.account_id == account_id)
        if from_date is not None:
            statement = statement.where(schema.postings.c.effective_date >= from_date)
        if through_date is not None:
            statement = statement.where(
                schema.postings.c.effective_date <= through_date
            )
        order = (
            schema.postings.c.effective_date,
            schema.postings.c.posting_id,
            schema.lines.c.line_no,
        )
        if cursor is not None:
            statement = statement.where(
                tuple_(*order)
                > (cursor.effective_date, cursor.posting_id, cursor.line_no)
            )
        rows = (
            (
                await self._connection.execute(
                    statement.order_by(*order).limit(limit + 1)
                )
            )
            .mappings()
            .all()
        )
        items = tuple(
            LedgerEntry(
                book_id=row["book_id"],
                posting_id=row["posting_id"],
                account_id=row["account_id"],
                line_no=row["line_no"],
                effective_date=row["effective_date"],
                side=row["side"],
                amount_minor=int(row["amount_minor"]),
                delta_minor=int(row["amount_minor"])
                * (1 if row["side"] == "debit" else -1),
                description=row["description"],
                reference=row["reference"],
                kind=row["kind"],
                related_posting_id=row["related_posting_id"],
                recorded_at=row["recorded_at"],
            )
            for row in rows[:limit]
        )
        next_cursor = None
        if len(rows) > limit:
            last = items[-1]
            next_cursor = LedgerCursor(
                book_id,
                last.effective_date,
                last.posting_id,
                last.line_no,
                account_id,
                from_date,
                through_date,
            )
        return LedgerPage(items, next_cursor)
