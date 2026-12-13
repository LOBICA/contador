# Contador

Reusable bookkeeping library for caller-owned books and accounts. The supported
pure contract lives in `contador.bookkeeping`. It uses immutable DTOs and exact
integer minor units, independent of client policy or external services.

## Supported bookkeeping contract

```python
from datetime import date
from decimal import Decimal
from uuid import uuid4

from contador.bookkeeping import (
    Account, Book, PostingDraft, PostingLine, account_deltas, validate_posting,
)

book = Book(uuid4(), "Household", currency="USD", minor_unit_exponent=2)
bank = Account(uuid4(), book.book_id, "Bank")
income = Account(uuid4(), book.book_id, "Income")
draft = PostingDraft(
    posting_id=uuid4(),
    book_id=book.book_id,
    effective_date=date(2026, 1, 2),
    description="Example receipt",
    lines=(
        PostingLine(bank.account_id, "debit", Decimal("1234.56")),
        PostingLine(income.account_id, "credit", Decimal("1234.56")),
    ),
    reference="caller-reference",
)
journal = validate_posting(
    book, {bank.account_id: bank, income.account_id: income}, draft
)
assert journal.debit_total_minor == journal.credit_total_minor == 123456
assert account_deltas(journal) == {
    bank.account_id: 123456,
    income.account_id: -123456,
}
```

Callers supply UUID identities. `Book`, `Account`, `PostingLine` and
`PostingDraft` are frozen. Their constructors validate intrinsic fields, including
nonblank names/description, UUIDs, an actual date, debit/credit side, and an
immutable ordered tuple of lines. A reference may be a string or `None`.
Constructing these objects creates no account effect or persistent transaction.

| Public DTO | Fields |
| --- | --- |
| `Book` | `book_id: UUID`, `name: str`, `currency: str = "USD"`, `minor_unit_exponent: int = 2` |
| `Account` | `account_id: UUID`, `book_id: UUID`, `name: str` |
| `PostingLine` | `account_id: UUID`, `side: "debit" or "credit"`, `amount: Decimal` |
| `PostingDraft` | `posting_id: UUID`, `book_id: UUID`, `effective_date: date`, `description: str`, `lines: tuple[PostingLine, ...]`, `reference: str or None = None` |
| `ValidatedLine` | `account_id: UUID`, `side: "debit" or "credit"`, `amount_minor: int` |
| `ValidatedPosting` | `posting_id: UUID`, `book_id: UUID`, `effective_date: date`, `description: str`, `currency: str`, `minor_unit_exponent: int`, `lines: tuple[ValidatedLine, ...]`, `debit_total_minor: int`, `credit_total_minor: int`, `reference: str or None = None` |

All DTOs are frozen. Normalized lines require positive integer minor units, and
normalized journals require accurate, equal, nonzero integer totals.

Each book declares one uppercase three-letter currency and a minor-unit exponent
from 0 through 6. Defaults are USD and 2. The library performs no currency catalog
lookup or conversion. Amounts must be finite, strictly positive `Decimal` values.
Transport callers parse exact decimal strings before entering this boundary.
Float, bool, integer and string monetary inputs are rejected by the typed core.

Money conversion uses Decimal coefficient/exponent digits and integer
arithmetic. USD/2 `1234.56` becomes `123456` minor units, and `1.2300` becomes
`123`. `1.001` cannot be represented at exponent 2 and is rejected without
rounding. Imports and conversion preserve caller decimal precision, rounding,
traps and flags. There is no four-digit precision or storage-size limit here.

`validate_posting(book, accounts, draft) -> ValidatedPosting` validates the book,
every supplied UUID-to-Account definition and the complete draft before returning
normalized instructions. Pass a mapping for one book. Each key must match its
account's UUID, each account must belong to the book, and every draft line must
reference a known account. Draft and book identities must match. Journals need
at least two lines, both debit and credit sides, and equal nonzero integer totals.
Submitted line order and metadata are preserved. Repeated account lines are legal.

`account_deltas(validated) -> dict[UUID, int]` returns a new detached dictionary
with debit-positive and credit-negative minor units. Repeated accounts aggregate,
including accounts with a zero net delta. These are journal deltas. A stored
balance or an account's normal side requires additional caller context.

`BookkeepingError` extends `ValueError` and exposes a stable `code`.

| Code | Rejected input |
| --- | --- |
| `invalid_book` | Invalid book type, identity, name, currency or exponent |
| `invalid_account` | Invalid account fields, mapping shape or key/identity mismatch |
| `invalid_posting` | Invalid draft/line type, identity, date, text, side or line shape, fewer than two lines, or draft/book mismatch |
| `invalid_amount` | Unsupported, nonfinite, nonpositive or inexact money, or invalid normalized integer units |
| `unknown_account` | A line references an account absent from the supplied mapping |
| `foreign_account` | A supplied account belongs to another book |
| `unbalanced_posting` | Debit/credit totals differ, a side is absent, or supplied normalized totals are inaccurate |

Invalid input leaves mappings, books, accounts and drafts unchanged. Constructors
check intrinsic fields and `validate_posting` rechecks them against the supplied
definitions. Creating a normalized DTO directly cannot prove external account
membership. Use `validate_posting` to establish that consistency.

Validated instructions remain pure values. Callers supply stable IDs. Revalidating
the same draft returns equivalent instructions without registering a transaction
or enforcing duplicate effects. Durable journal posting, ledger queries and
corrections are outside the pure validation API.

## Local checks

Use Python 3.12, Poetry 1.8.5 and poetry-plugin-export 1.8.0. This library declares
compatible dependency constraints in `pyproject.toml` and does not commit a
`poetry.lock`. Installation resolves those constraints and creates an ignored
local lock for the development environment. Consuming applications maintain
their own dependency locks.

```sh
poetry install --sync
poetry run pytest
poetry run black --check --workers 1 contador tests scripts
poetry run isort --check-only contador tests scripts
poetry run flake8 contador tests scripts
poetry run python scripts/smoke_wheel.py
```

These checks need no database, Redis, Assistant or financial evidence.
[ARCHITECTURE.md](ARCHITECTURE.md) describes the delivered boundaries.

The smoke script resolves or refreshes the ignored local lock before export,
builds a wheel, creates a fresh temporary virtual environment, installs
hash-checked public runtime dependencies from that local resolution, and
installs the wheel without editable links. It imports and exercises all supported
exports outside the source tree with isolated Python paths and hostile decimal
context. It requires public package-index access. Every subprocess is bounded,
and the temporary environment is removed after use. Use `--poetry /path/to/poetry`
when the selected tool is outside PATH.

## Optional PostgreSQL persistence

Install the public `postgres` extra for SQLAlchemy 2.0, Psycopg 3 and Alembic.
The pure core imports independently of these optional libraries.

```sh
make install-postgres
make test-postgres
```

`make test-postgres` explicitly creates an owned disposable PostgreSQL 16 Docker
container bound to a random loopback port, runs the integration tests with
synthetic data, then builds/installs the postgres-extra wheel in a fresh environment
and tests its packaged migration and posting against the same database. It removes
the owned container and temporary environments afterward. Docker must be available. Default
`make test` runs the service-free tests. No production database or credentials
are used by the disposable runner.

`contador.persistence.sqlalchemy.SqlAlchemyBookkeeper(connection)` accepts an
existing SQLAlchemy `AsyncConnection`. Construction performs no I/O. The adapter
exposes `await register_book(book) -> Book`,
`await register_account(account) -> Account` and
`await post(draft: PostingDraft) -> PostingResult`. Definitions are immutable. Matching
registration returns the stored definition, and conflicting reuse raises
`PersistenceError` with code `definition_conflict`. Account identity is scoped by
book, so two books can reuse the same account UUID. A missing book raises
`not_found`. Core input errors retain their `BookkeepingError` codes.

Every method requires an active caller-owned PostgreSQL READ COMMITTED
transaction. Closed, invalidated, absent, unsupported-isolation and autocommit
connections raise `invalid_transaction` before writes. The adapter inspects the
existing driver connection when verifying autocommit. It acquires no alternative
connection and performs no commit, rollback, savepoint, retry or ORM flush.
Database errors and cancellation propagate unchanged. Let any error escape the
encompassing caller transaction so all application and bookkeeping work rolls
back. Catching an error and committing partial work is unsupported.

Given your existing async engine and an application-owned ORM row, the session
handoff is explicit.

```python
from sqlalchemy.ext.asyncio import AsyncSession
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper

async with AsyncSession(engine) as session:
    async with session.begin():
        session.add(application_row)
        await session.flush()  # The caller flushes its own pending ORM state.
        bookkeeper = SqlAlchemyBookkeeper(await session.connection())
        await bookkeeper.register_book(book)
        await bookkeeper.register_account(bank)
        await bookkeeper.register_account(income)
        result = await bookkeeper.post(draft)
```

An existing connection from `async with engine.begin() as connection` works
directly. The same physical transaction owns both application and library rows.
Successful registration and posting writes remain subject to caller commit or rollback.

### Atomic posting and canonical replay

`PostingResult`, imported from `contador.persistence.sqlalchemy`, is frozen and
contains `posting: ValidatedPosting` and `replayed: bool`. `post` loads registered
book/account definitions scoped by book ID and calls the supported pure validator.
It accepts a draft, so asserted normalized DTOs cannot supply trusted currency,
precision or account membership. Invalid input is rejected before journal writes.

Identity is `(book_id, posting_id)`. The first caller claims the header with
PostgreSQL `INSERT ON CONFLICT DO NOTHING RETURNING`, then writes all ordered lines
in the same physical caller transaction. A competing caller waits for the unique
claim's transaction. After a committed winner, the loser uses subsequent scoped
READ COMMITTED SELECT statements to load complete stored content. Identical
canonical content returns `replayed=True`. A rolled-back winner leaves the
contender free to create the journal with `replayed=False`.

Canonical content includes effective date, exact description/reference and the
ordered `(account_id, side, amount_minor)` lines. Decimal trailing-zero spelling
normalizes to identical minor units. Line order remains significant. Changed
content raises `idempotency_conflict` without overwriting the existing journal.
Book/account/posting UUIDs can be reused independently in another book scope.

The adapter rejects per-line or posting totals above `10**38 - 1` minor units with
`storage_limit` before INSERT. It performs no rounding or truncation. The pure
core retains its unrestricted integer contract. Stored journals/lines have no
edit/delete API. Application operation identity and authorization belong to the
embedding caller.

| Persistence code | Meaning |
| --- | --- |
| `invalid_transaction` | Missing live PostgreSQL READ COMMITTED transaction, or autocommit |
| `not_found` | Selected book is unregistered |
| `definition_conflict` | Reused book/account identity has different immutable fields |
| `idempotency_conflict` | Reused book/posting identity has different canonical content |
| `storage_limit` | A normalized line or total exceeds 38 integer digits |

`PersistenceError` extends `BookkeepingError`. Unexpected database exceptions and
cancellation propagate unchanged to the caller's rollback. Successful replay
leaves the caller transaction usable for additional application work.

Balances derive from exact database line sums. A caller can inspect committed
effects using its scoped database connection.

```sql
SELECT account_id,
       SUM(CASE side WHEN 'debit' THEN amount_minor ELSE -amount_minor END)
FROM contador_lines
WHERE book_id = :book_id
GROUP BY account_id;
```

This is debit-positive aggregation. The supported read APIs below apply explicit
effective-date filters. Normal-side interpretation remains caller policy.

### Scoped ledger reads

After applying schema v2, the same caller transaction can use these methods.

```python
stored = await bookkeeper.get_posting(book.book_id, draft.posting_id)
balance = await bookkeeper.balance(book.book_id, bank.account_id, as_of=date(2026, 1, 31))
page = await bookkeeper.ledger(
    book.book_id, account_id=bank.account_id,
    from_date=date(2026, 1, 1), through_date=date(2026, 1, 31), limit=2,
)
if page.next_cursor is not None:
    next_page = await bookkeeper.ledger(
        book.book_id, account_id=bank.account_id,
        from_date=date(2026, 1, 1), through_date=date(2026, 1, 31),
        limit=2, cursor=page.next_cursor,
    )
```

`StoredPosting` contains `posting: ValidatedPosting`, `kind`,
`related_posting_id` and `recorded_at`. Kinds are `standard`, `opening`,
`adjustment` and `reversal`. `recorded_at` is an aware timestamp or `None` for
unknown legacy recording time. `AccountBalance` contains book/account IDs,
currency/exponent, unsigned debit and credit integer totals, their debit-minus-
credit `balance_minor`, and the requested `as_of`.

Balance `as_of` is an inclusive financial effective DATE cutoff. `None` includes
all currently visible postings. Ledger date bounds are inclusive too. Recorded
time is traceability metadata and never a financial cutoff. A later backdated
posting can change an earlier as-of balance. Reads follow the caller's transaction
visibility, with no cross-request snapshot or historical-known-time reconstruction.

`LedgerPage.items` is an immutable tuple of `LedgerEntry` rows exposing book,
posting and account IDs, line number, effective date, side, integer amount/signed
delta, description/reference and provenance metadata. Entries sort ascending by
`(effective_date, posting_id, line_no)`. The database fetches at most `limit + 1`
rows, with `limit` restricted to 1 through 200. There is no running balance cache.

`LedgerCursor` stores the last effective-date/posting/line tuple and binds it to
the original book/account/date filters. Reuse those filters on the next page.
Invalid types, reversed dates, limits, cursor positions or mismatched filters
raise `PersistenceError(code="invalid_query")`. Unknown scoped book/account/
posting identities raise `not_found`. Cursor traversal is complete for a fixed
dataset. Concurrent/backdated inserts can affect subsequent reads under normal
READ COMMITTED visibility.

### Opening and linked corrections

`post_opening(draft)` requires a nonblank source/cutover `reference` and a stable
caller posting ID. Multiple explicit batches may use the same reference; replay
identity is `(book_id, posting_id)`. Missing/blank references raise
`BookkeepingError(code="invalid_posting")`.

`post_adjustment(original_posting_id, draft)` writes arbitrary caller-selected
balanced lines linked to an existing same-book posting. Multiple adjustments and
links to prior corrections are allowed. `reverse(book_id, original_posting_id,
*, posting_id, effective_date, description, reference=None)` writes the original
normalized lines in their original order with debit/credit swapped. Exact Decimal
reconstruction from integer minor units is independent of ambient precision.
Both commands preserve the original and use new IDs, dates and reasons chosen by
the caller. Unknown, foreign or self-linked originals raise `invalid_link`
before mutation.

All commands share `post` validation, persisted definitions and native identity
claim. Replay compares financial content plus kind and original link; changed
content/provenance raises `idempotency_conflict`. Retrying the same reversal ID
replays successfully. The partial unique index allows only one full reversal per
original, including concurrent distinct IDs. Its known collision raises
`PersistenceError(code="already_reversed")`; PostgreSQL leaves the transaction
aborted, so the caller must let the error escape and roll back the whole outer
transaction. Unrelated database errors and cancellation propagate unchanged.
The adapter never commits, rolls back, starts savepoints or retries.

The packaged [`examples/linked_ledger.py`](examples/linked_ledger.py) accepts an
already active caller connection after explicit v1/v2 migration. It opens 100,
receives 40, reads 140, reverses 40 on a later date and reads 100, retaining the
original and proving date-cutoff/page/replay behavior. It owns neither schema nor
connectivity nor settlement. Real clients persist operation IDs for retries;
account selection and authorization remain application policy.

### Application-owned migration history

Keep the application revision that imports and calls
`contador.persistence.migrations.v1.upgrade()`. Use the packaged
[`examples/contador_schema_v1.py`](examples/contador_schema_v1.py) as the minimal
revision example, setting its parent to your application's actual previous
revision. Run it through your existing Alembic environment and transaction.
`v1.downgrade()` is the explicit counterpart for disposable tests or an
application-controlled rollback of schema ownership. Follow it with a revision
calling `contador.persistence.migrations.v2.upgrade()`, using
[`examples/contador_schema_v2.py`](examples/contador_schema_v2.py) with your actual
application revision IDs/order. The current adapter/read API requires v2.

The frozen v1 helper creates only `contador_books`, `contador_accounts`,
`contador_postings` and `contador_lines`. Your application owns the sole Alembic
history/version table and revision ordering. The helper creates no database or
second migration history and is never called on import or adapter construction.
Apply the revision to an existing PostgreSQL database before using the adapter.
The caller supplies database connectivity and schema/runtime permissions through
its own configuration. Contador defines no connection URL setting or deployment.

Composite keys and foreign keys enforce book/account/posting scope. Journal
header totals and positive line amounts use `NUMERIC(38,0)`, with side, exponent,
order and equal-positive-total checks. Metadata is exposed by
`contador.persistence.schema` for callers inspecting the owned tables. Historical
v1 definitions remain fixed when later schemas evolve.

The additive v2 helper leaves v1 unchanged and adds posting kind/link metadata,
a same-book original-posting FK, provenance checks, a partial unique full-reversal
index, and indexes for effective-date paging and account lookup. Existing rows
become `standard` with no link. It adds nullable `recorded_at` without a default,
then installs `clock_timestamp()` as the new-row default. Legacy timestamps stay
unknown.

`v2.downgrade()` is an explicit online operation. It takes the migration's DDL
lock before checking data and refuses to discard any opening/correction
provenance. Offline downgrade is rejected because that data guard cannot run.
A deliberately allowed standard-only downgrade removes v2 metadata, including
ordinary recording timestamps, while preserving financial rows and frozen v1.

There is no mutable balance cache, authorization layer or ledger query service.
The PR/main CI workflow starts without a committed library lock. Its separate
pure and PostgreSQL16 jobs resolve declared constraints using pinned
Poetry/export tooling. `make validate` runs formatting/lint, service-free tests
and pure-wheel installation. `make test-postgres` additionally proves native
uniqueness waiting with independent connections, winner rollback, canonical
conflicts, and rollback after header/partial-line failure or cancellation. It also
tests the installed optional extra through an application-owned migration history.

## Legacy compatibility

`contador.core.entities`, `contador.core.accounting` and
`contador.core.manager` remain unsupported prototype internals. Their mutable
accounts, chart, invoice, payroll and tax helpers carry no compatibility promise
for the supported bookkeeping contract. Existing regressions remain applicable
to their retained behavior. Importing legacy modules preserves caller decimal
context. New clients should use `contador.bookkeeping`.

Neighborhood fees, allocations, period handling and bank matching remain client
policy. Supported ledger/opening/correction methods do not implement those rules.

## Future client consumption

Clients consume this installable library directly from
<https://github.com/LOBICA/contador> using an explicit existing release tag after
the required bookkeeping changes merge and are released. The tag and compatible
dependency lock establish the selected version. Release publication remains an
explicit delivery step after the required work merges. Floating branches, editable sibling checkouts and copied
source are outside that consumption contract. Registry publication is optional
and is not a prerequisite for direct GitHub-tag consumption.
