# Contador architecture

Contador is a Python 3.12 bookkeeping library packaged with Poetry. The supported
boundary starts with the pure `contador.bookkeeping` module, which owns no client
workflow, external resource or persistent state. An optional PostgreSQL adapter
adds explicit schema ownership and caller-transaction registration/posting.

## Pure input and money boundary

`Book`, `Account`, `PostingLine` and `PostingDraft` are frozen stdlib dataclasses.
They preserve caller-supplied UUID identities, immutable line order, date and
metadata while validating intrinsic fields. Books declare an uppercase
three-letter currency and minor-unit exponent 0 through 6, with USD/2 defaults.

Exact money normalization reads finite positive Decimal coefficient/exponent
digits and computes integer minor units. It rejects excess fractional precision
without rounding. It performs no Decimal arithmetic or context mutation and has
no persistence-specific integer-size cap. `BookkeepingError` provides stable
machine-readable validation codes. The module depends only on the Python
standard library, independent of Pydantic, database or client frameworks.

`validate_posting` validates every supplied account definition against one book,
matches line account identities, normalizes amounts and checks equal nonzero
debit/credit totals. It returns frozen `ValidatedPosting` and `ValidatedLine`
values with preserved caller metadata and submitted line order. Repeated account
lines are legal. All totals use integer arithmetic.

`account_deltas` returns a fresh debit-positive, credit-negative dictionary,
aggregating repeated accounts and retaining zero net deltas. These values describe
one journal's instructions. No account, mapping or draft is mutated. Constructors
validate intrinsic DTO invariants, while `validate_posting` establishes external
account membership. There is no transaction registry or duplicate-effect guard.

## Retained prototype boundary

`contador.core.entities` retains the original mutable Pydantic object graph.
`contador.core.accounting` contains its prototype chart, and
`contador.core.manager` contains prototype invoice/payroll/tax workflows. These
modules are unsupported internals, separate from the supported pure contract.
Their import-time decimal precision mutation has been removed, and default zero
constants use exact strings to preserve caller traps and flags during import.
No legacy business feature rewrite or compatibility adapter is introduced.

## Optional PostgreSQL persistence

The `postgres` extra supplies SQLAlchemy 2.0, Psycopg 3 and Alembic. Importing the
pure core does not import these libraries. `persistence.sqlalchemy` accepts an
existing AsyncConnection and exposes immutable book/account registration and
atomic journal posting through `SqlAlchemyBookkeeper`.
Construction performs no external I/O. Registration uses native PostgreSQL
conflict handling followed by a scoped fresh read for matching definitions or a
typed `definition_conflict`. Unknown parent books yield `not_found`.

`post(PostingDraft)` loads current scoped definitions and invokes the supported
pure validator before any journal INSERT. It enforces a 38-integer-digit storage
limit on every line and header total, without constraining the pure core's integer
precision. Frozen `PostingResult` carries `ValidatedPosting` and a replay flag.

Identity is composite book/posting UUID. A native PostgreSQL
`INSERT ON CONFLICT DO NOTHING RETURNING` claims the immutable header. The winner
writes all ordered lines in the caller transaction. A loser reads fresh scoped
SELECT statements after the unique conflict wait and compares complete canonical
date/text/reference/ordered normalized lines. Equal content replays; changed
content raises `idempotency_conflict`. Winner rollback allows a contender to claim
the journal. No duplicate effect or content overwrite is introduced.

The caller owns the live READ COMMITTED transaction, physical connection and
commit/rollback. Guards reject absent/closed/invalidated connections, other
isolation levels and driver autocommit before writes. Existing driver state is
inspected without acquiring a second connection. AsyncSession callers explicitly
flush their application state and pass `await session.connection()`. The adapter
never creates an engine/session, flushes ORM state, opens savepoints, settles or
retries caller work. Errors and cancellation escape to caller rollback.

`persistence.migrations.v1` freezes the four prefixed schema definitions and
explicit upgrade/downgrade helpers. They run only in the embedding application's
active Alembic context, affecting contador tables while that application owns
revision order, its single version table and migration transaction. The packaged
embedding revision example demonstrates that boundary. `persistence.schema`
exposes the current table metadata without startup DDL.

Books own currency/exponent definitions. Accounts use composite book/account
identity. Posting headers use composite book/posting identity and equal positive
`NUMERIC(38,0)` totals. Ordered lines use composite book/posting/line identity,
same-book account/posting foreign keys, valid sides and positive integer storage.
Current balances derive from exact committed database line sums with positive
debits and negative credits. There is no mutable balance cache or ledger query
service. SQLAlchemy metadata is an internal storage boundary for later ledger
clients; opening, as-of queries and corrections remain subsequent work.

## Ownership and delivery

Clients own their financial policy, identifiers and persistence transactions.
Successful posting writes remain uncommitted until the caller settles the shared
transaction. Subsequent ledger tasks supply queries, opening and correction services. The library has no
stored balance cache or business authorization.

Focused tests cover frozen DTOs, complete validation, stable error codes, exact
conversion, detached deltas and unchanged input snapshots under hostile decimal
contexts, including fresh-process legacy imports. Existing prototype regressions
remain green. Poetry preserves the existing package layout and resolves declared
public dependency constraints into a generated local lock. The library does not
commit that file, and consuming applications retain their own dependency locks.

`scripts/smoke_wheel.py` builds and installs a non-editable wheel in a fresh
temporary virtual environment using hash-checked public dependencies exported from
the generated local resolution. The script creates or refreshes that local lock
before export, including when invoked from a fresh checkout.
`scripts/check_installed_bookkeeping.py` proves all supported exports originate
from that installation and exercises the exact-money example outside the source
tree. It blocks framework/database/client imports from the pure module. The
installation check needs public package-index access. No infrastructure or
secret configuration is required for the pure library. Optional persistence
requires an existing PostgreSQL database, explicit application migration and
caller-managed credentials/permissions. No deployment manifests or connection
configuration are owned by this package.

`make test-postgres` owns a disposable loopback-bound PostgreSQL16 container and
explicit test invocation. Integration tests run the packaged frozen helper
through a real application Alembic revision, verify constraints and reopened
definitions, and prove application-row plus journal commit/rollback using both
AsyncConnection and AsyncSession. Independent connection tests observe native
unique-claim waiting via `pg_blocking_pids`, then exercise identical/conflicting
replay and winner rollback. Fault injection after header and a partial line,
including a real database error and cancellation, verifies fresh-connection zero
effects after caller rollback. Tests validate the server major version and bound
all task/subprocess/database waits. No production service is used.

The same explicit runner invokes `scripts/smoke_wheel.py --postgres`, installing
hash-checked optional dependencies and a non-editable wheel in a fresh environment.
`scripts/check_installed_postgres.py` verifies installed origins and the packaged
application revision, runs offline helper SQL and real explicit app-owned
upgrade/post/replay/downgrade against the owned test database. The GitHub PR/main
workflow runs separate pure and PostgreSQL16 validation jobs with pinned tooling,
starting from declared constraints without a committed library lock. This delivery
policy does not change runtime adapter/schema ownership or consumer tag/lock
provenance.

Future clients select an existing explicit release tag from the GitHub
repository after required bookkeeping work merges and is released. Release
selection/publication and client activation belong to subsequent delivery.
