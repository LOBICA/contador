# Contador architecture

Contador is a Python 3.12 bookkeeping library packaged with Poetry. The supported
boundary starts with the pure `contador.bookkeeping` module, which owns no client
workflow, external resource or persistent state. An optional PostgreSQL adapter
adds explicit schema ownership, caller-transaction registration/posting and
bounded financial-date reads.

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
exposes the current table metadata without startup DDL. It copies v1 definitions
before adding current v2 metadata, preserving the frozen v1 objects/source.

`persistence.migrations.v2` adds kind/link metadata, a same-book original-posting
FK and checks, full-reversal uniqueness, and indexes supporting book/effective-
date paging and book/account lookup. A nullable recording timestamp is added
without backfill before its insertion-time default is installed. Legacy times
remain unknown. An explicit online downgrade holds a DDL lock while checking and
refuses loss of opening/correction provenance. Standard-only downgrade can remove
recording metadata. No migration runs on import or serving.

Books own currency/exponent definitions. Accounts use composite book/account
identity. Posting headers use composite book/posting identity and equal positive
`NUMERIC(38,0)` totals. Ordered lines use composite book/posting/line identity,
same-book account/posting foreign keys, valid sides and positive integer storage.
Current balances derive from exact database line sums with positive debits and
negative credits. `balance` applies an optional inclusive effective-date cutoff.
`get_posting` returns validated instructions with stored kind/link/recording
metadata. `ledger` joins scoped headers/lines, applies inclusive date/account
filters and a tuple keyset, orders by effective date/posting UUID/line number and
fetches only limit+1 rows, with limit 1 through 200. Frozen DTOs in
`persistence.ledger` preserve results and bind cursors to their original filters.
Invalid queries/cursors raise `invalid_query`; unknown scoped identities raise
`not_found`. No mutable balance cache or cross-request snapshot is introduced.

Effective dates govern financial queries. Recording timestamps describe insertion
only, so later backdated entries can change earlier as-of answers.

Opening, adjustment and full-reversal methods delegate to the same validated
private claim/write path as ordinary posting, adding kind and original-link to
canonical replay equality without changing pure DTO/result signatures. Openings
require an explicit source reference; multiple batches are allowed. Adjustments
accept caller-chosen balanced lines, while reversal reconstructs exact Decimal
amounts from normalized integer lines and swaps sides without changing order.
All originals remain immutable and links stay in the same book. Self/missing/
foreign links fail before writes. The partial unique reversal index resolves
concurrent distinct reversal IDs; only its exact named uniqueness error maps to
`already_reversed`, leaving PostgreSQL aborted for caller outer rollback. Same-ID
retries replay. Other database errors/cancellation propagate unchanged.

## Ownership and delivery

Clients own their financial policy, identifiers and persistence transactions.
Successful posting writes remain uncommitted until the caller settles the shared
transaction. The current read API supplies scoped balances and ledger pages.
Opening and correction commands create new linked postings. The library has no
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
application revisions, runs offline v1 helper SQL and real populated
v1-to-v2 upgrade/post/replay/read/downgrade against the owned test database. This
proves unknown legacy timestamps and new insertion metadata from installed code.
The installed `examples/linked_ledger.py` receives the caller connection and
exercises opening 100, receipt 40, balance 140, later reversal 40 and balance 100,
including original immutability, same-ID replay and bounded pages. Installed
smoke also proves guarded provenance downgrade refusal before explicit cleanup
of its owned disposable test rows. Runtime code exposes no delete operation.
Real independent-connection reversal tests cover same-ID replay, distinct-ID
uniqueness, winner rollback and aborted-transaction handling. Ledger tests cover
tied-date paging, filter-bound cursors, large exact totals,
the maximum bounded page, migration provenance checks and guarded downgrade.
The GitHub PR/main
workflow runs separate pure and PostgreSQL16 validation jobs with pinned tooling,
starting from declared constraints without a committed library lock. This delivery
policy does not change runtime adapter/schema ownership or consumer tag/lock
provenance.

Future clients select an existing explicit release tag from the GitHub
repository after required bookkeeping work merges and is released. Release
selection/publication and client activation belong to subsequent delivery.
