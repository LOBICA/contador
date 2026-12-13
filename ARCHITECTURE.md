# Contador architecture

Contador is a Python 3.12 bookkeeping library packaged with Poetry. The supported
boundary is the pure `contador.bookkeeping` module. It owns no client workflow,
external resource or persistent state.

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

## Ownership and delivery

Clients own their financial policy, account identifiers and future persistence
transactions. Contador's later persistence/ledger tasks will define durable
posting, idempotency, queries, opening and correction services. The current
module holds no stored balances, transaction registry or database schema.

Focused tests cover frozen DTOs, complete validation, stable error codes, exact
conversion, detached deltas and unchanged input snapshots under hostile decimal
contexts, including fresh-process legacy imports. Existing prototype regressions
remain green. Poetry preserves the existing package layout and public lock.

`scripts/smoke_wheel.py` builds and installs a non-editable wheel in a fresh
temporary virtual environment using hash-checked locked public dependencies.
`scripts/check_installed_bookkeeping.py` proves all supported exports originate
from that installation and exercises the exact-money example outside the source
tree. It blocks framework/database/client imports from the pure module. The
installation check needs public package-index access. No infrastructure or
secret configuration is required for the library.

Future clients select an existing explicit release tag from the GitHub
repository after required bookkeeping work merges and is released. Release
selection/publication and client activation belong to subsequent delivery.
