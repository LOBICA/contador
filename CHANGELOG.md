# Changelog

## Unreleased

- Add referenced openings, linked balanced adjustments and exact full reversals
  through the shared caller-transaction path, with provenance-aware replay.
- Enforce one full reversal under real concurrent callers, preserving originals
  and requiring outer rollback after known reversal uniqueness failures.
- Package and validate the installed opening 100/receipt 40/reversal 40 client
  example, including guarded migration rollback and effective-date/page reads.

- Add explicit additive schema-v2 provenance, unknown legacy recording times,
  guarded downgrade and indexes without changing frozen v1.
- Add immutable stored-posting/balance/ledger DTOs and scoped inclusive
  effective-date queries with bounded filter-bound keyset pagination.
- Remove the committed library lockfile and ignore locally generated resolutions.
  Fresh pure and PostgreSQL installs resolve declared constraints, while wheel
  checks prepare a local resolution before export. Consumer locks stay unchanged.
- Add validated atomic journal posting with pre-write storage bounds, native
  PostgreSQL duplicate claims and complete canonical replay comparison.
- Prove independent-connection replay/winner rollback and application+journal
  rollback after partial writes, database errors and cancellation.
- Add real installed-postgres-extra migration/posting smoke and separate pure/
  PostgreSQL16 CI jobs using declared public dependency constraints.
- Add the optional PostgreSQL schema-v1 Alembic helper and explicit embedding
  revision example with scoped immutable tables and exact integer storage.
- Add caller-owned READ COMMITTED book/account registration, definition replay
  and typed transaction/definition errors, including autocommit rejection.
- Add explicit disposable PostgreSQL16 migration, constraint and caller rollback
  integration tests.
- Add complete same-book journal validation and immutable balanced instructions,
  preserving line order and rejecting invalid input without account effects.
- Add detached debit-positive/credit-negative integer account deltas and a clean
  non-editable installed-wheel public-contract smoke check.
- Add immutable book/account/posting input DTOs and stable validation errors in
  the supported pure bookkeeping module.
- Normalize Decimal amounts to exact integer minor units without ambient
  precision dependence or rounding.
- Remove legacy import-time decimal precision and float-default side effects.
- Document the supported pure boundary and retained unsupported prototype APIs.
