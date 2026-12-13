# Changelog

## Unreleased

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
