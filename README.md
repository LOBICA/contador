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
or enforcing duplicate effects. Durable transaction/idempotency, ledger queries
and corrections are delivered by subsequent tasks.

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
