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

Use Python 3.12, Poetry 1.8.5 and poetry-plugin-export 1.8.0 with the committed lock.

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

The smoke script builds a wheel, creates a fresh temporary virtual environment,
installs hash-checked public runtime dependencies exported from the lock, and
installs the wheel without editable links. It imports and exercises all supported
exports outside the source tree with isolated Python paths and hostile decimal
context. It requires public package-index access. Every subprocess is bounded,
and the temporary environment is removed after use. Use `--poetry /path/to/poetry`
when the selected tool is outside PATH.

## Optional PostgreSQL registration and schema

Install the public `postgres` extra for SQLAlchemy 2.0, Psycopg 3 and Alembic.
The pure core imports independently of these optional libraries.

```sh
make install-postgres
make test-postgres
```

`make test-postgres` explicitly creates an owned disposable PostgreSQL 16 Docker
container bound to a random loopback port, runs the integration tests with
synthetic data, and removes that container. Docker must be available. Default
`make test` runs the service-free tests. No production database or credentials
are used by the disposable runner.

`contador.persistence.sqlalchemy.SqlAlchemyBookkeeper(connection)` accepts an
existing SQLAlchemy `AsyncConnection`. Construction performs no I/O. The current
adapter exposes `await register_book(book) -> Book` and
`await register_account(account) -> Account`. Definitions are immutable. Matching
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
```

An existing connection from `async with engine.begin() as connection` works
directly. The same physical transaction owns both application and library rows.
Successful registration writes remain subject to the caller's commit or rollback.

### Application-owned migration history

Add an application revision that imports and calls
`contador.persistence.migrations.v1.upgrade()`. Use the packaged
[`examples/contador_schema_v1.py`](examples/contador_schema_v1.py) as the minimal
revision example, setting its parent to your application's actual previous
revision. Run it through your existing Alembic environment and transaction.
`v1.downgrade()` is the explicit counterpart for disposable tests or an
application-controlled rollback of schema ownership.

The frozen v1 helper creates only `contador_books`, `contador_accounts`,
`contador_postings` and `contador_lines`. Your application owns the sole Alembic
history/version table and revision ordering. The helper creates no database or
second migration history and is never called on import or adapter construction.
Apply the revision to an existing PostgreSQL database before using registration.
The caller supplies database connectivity and schema/runtime permissions through
its own configuration. Contador defines no connection URL setting or deployment.

Composite keys and foreign keys enforce book/account/posting scope. Journal
header totals and positive line amounts use `NUMERIC(38,0)`, with side, exponent,
order and equal-positive-total checks. Metadata is exposed by
`contador.persistence.schema` for callers inspecting the owned tables. Historical
v1 definitions remain fixed when later schemas evolve.

Journal posting/replay, pre-write monetary storage-limit checks and concurrency
proof are the next persistence phase. There is currently no mutable balance cache,
authorization layer or ledger query service.

## Legacy compatibility

`contador.core.entities`, `contador.core.accounting` and
`contador.core.manager` remain unsupported prototype internals. Their mutable
accounts, chart, invoice, payroll and tax helpers carry no compatibility promise
for the supported bookkeeping contract. Existing regressions remain applicable
to their retained behavior. Importing legacy modules preserves caller decimal
context. New clients should use `contador.bookkeeping`.

Ledger/as-of queries, opening balances and correction services belong to later
tasks. Neighborhood
fees, allocations and bank matching remain client policy.

## Future client consumption

Clients consume this installable library directly from
<https://github.com/LOBICA/contador> using an explicit existing release tag after
the required bookkeeping changes merge and are released. The tag and compatible
dependency lock establish the selected version. No tag is selected or published
by this pure-core task. Floating branches, editable sibling checkouts and copied
source are outside that consumption contract. Registry publication is optional
and is not a prerequisite for direct GitHub-tag consumption.
