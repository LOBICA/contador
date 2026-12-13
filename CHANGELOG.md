# Changelog

## Unreleased

- Add immutable book/account/posting input DTOs and stable validation errors in
  the supported pure bookkeeping module.
- Normalize Decimal amounts to exact integer minor units without ambient
  precision dependence or rounding.
- Remove legacy import-time decimal precision and float-default side effects.
- Document the supported pure boundary and retained unsupported prototype APIs.
