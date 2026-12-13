# Contador

Reusable bookkeeping library for caller-owned books and accounts. The supported
pure contract lives in `contador.bookkeeping`. It uses immutable DTOs and exact
integer minor units, independent of client policy or external services.

## Delivered input contract

```python
from datetime import date
from decimal import Decimal
from uuid import uuid4

from contador.bookkeeping import Account, Book, PostingDraft, PostingLine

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
```

Callers supply UUID identities. `Book`, `Account`, `PostingLine` and
`PostingDraft` are frozen. Their constructors validate intrinsic fields, including
nonblank names/description, UUIDs, an actual date, debit/credit side, and an
immutable ordered tuple of lines. A reference may be a string or `None`.
Constructing these objects creates no account effect or persistent transaction.

Each book declares one uppercase three-letter currency and a minor-unit exponent
from 0 through 6. Defaults are USD and 2. The library performs no currency catalog
lookup or conversion. Amounts must be finite, strictly positive `Decimal` values.
Transport callers parse exact decimal strings before entering this boundary.
Float, bool, integer and string monetary inputs are rejected by the typed core.

The internal money conversion uses Decimal coefficient/exponent digits and integer
arithmetic. USD/2 `1234.56` becomes `123456` minor units, and `1.2300` becomes
`123`. `1.001` cannot be represented at exponent 2 and is rejected without
rounding. Imports and conversion preserve caller decimal precision, rounding,
traps and flags. There is no four-digit precision or storage-size limit here.

`BookkeepingError` extends `ValueError` and exposes a stable `code`. Current
intrinsic validation uses `invalid_book`, `invalid_account`, `invalid_posting`
and `invalid_amount`. Complete journal/account consistency validation and detached
account deltas are the next implementation phase. DTO construction alone does
not assert that a draft is balanced or that its accounts belong to its book.

## Local checks

Use Python 3.12 and the committed Poetry lock.

```sh
poetry install --sync
poetry run pytest
poetry run black --check --workers 1 contador tests
poetry run isort --check-only contador tests
poetry run flake8 contador tests
```

These checks need no database, Redis, Assistant or financial evidence.
[ARCHITECTURE.md](ARCHITECTURE.md) describes the delivered boundaries.

## Legacy compatibility

`contador.core.entities`, `contador.core.accounting` and
`contador.core.manager` remain unsupported prototype internals. Their mutable
accounts, chart, invoice, payroll and tax helpers carry no compatibility promise
for the supported bookkeeping contract. Existing regressions remain applicable
to their retained behavior. Importing legacy modules preserves caller decimal
context. New clients should use `contador.bookkeeping`.

Durable caller transactions, duplicate-posting enforcement, ledger/as-of queries,
opening balances and correction services belong to later tasks. Neighborhood
fees, allocations and bank matching remain client policy.

## Future client consumption

Clients consume this installable library directly from
<https://github.com/LOBICA/contador> using an explicit existing release tag after
the required bookkeeping changes merge and are released. The tag and compatible
dependency lock establish the selected version. No tag is selected or published
by this pure-core task. Floating branches, editable sibling checkouts and copied
source are outside that consumption contract. Registry publication is optional
and is not a prerequisite for direct GitHub-tag consumption.
