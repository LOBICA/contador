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

Complete same-book/account journal validation and detached debit-positive,
credit-negative account deltas remain the next implementation phase. Current
DTO construction has no account effects and makes no durable posting guarantee.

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

Focused tests cover frozen DTOs, intrinsic validation, exact conversion and
hostile decimal contexts, including fresh-process legacy imports. Existing
prototype regressions remain green. Poetry preserves the existing package
layout and public dependency lock. No infrastructure or secret configuration is
required for this pure phase.

Future clients select an existing explicit release tag from the GitHub
repository after required bookkeeping work merges and is released. Release
selection/publication and client activation belong to subsequent delivery.
