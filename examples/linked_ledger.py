"""Demonstrate client-selected accounts and dates in one supplied transaction."""

from datetime import date
from decimal import Decimal
from uuid import uuid4

from sqlalchemy.ext.asyncio import AsyncConnection

from contador.bookkeeping import Account, Book, PostingDraft, PostingLine
from contador.persistence.sqlalchemy import SqlAlchemyBookkeeper


async def run_example(connection: AsyncConnection) -> None:
    """Use installed bookkeeping without owning connectivity, schema or settlement.

    The embedding application has already applied v1 then v2 and begun a READ
    COMMITTED transaction. These illustrative account/date choices are client
    policy. Real clients retain operation IDs across retries instead of generating
    fresh IDs for the same operation.
    """
    adapter = SqlAlchemyBookkeeper(connection)
    book = Book(uuid4(), "Client example")
    bank = Account(uuid4(), book.book_id, "Bank")
    equity = Account(uuid4(), book.book_id, "Opening equity")
    collections = Account(uuid4(), book.book_id, "Collections")
    await adapter.register_book(book)
    for account in (bank, equity, collections):
        await adapter.register_account(account)

    opening = PostingDraft(
        uuid4(),
        book.book_id,
        date(2026, 1, 1),
        "Opening",
        (
            PostingLine(bank.account_id, "debit", Decimal("100")),
            PostingLine(equity.account_id, "credit", Decimal("100")),
        ),
        reference="cutover-batch-1",
    )
    await adapter.post_opening(opening)
    assert (await adapter.post_opening(opening)).replayed
    receipt = PostingDraft(
        uuid4(),
        book.book_id,
        date(2026, 1, 2),
        "Receipt",
        (
            PostingLine(bank.account_id, "debit", Decimal("40")),
            PostingLine(collections.account_id, "credit", Decimal("40")),
        ),
    )
    await adapter.post(receipt)
    original = await adapter.get_posting(book.book_id, receipt.posting_id)
    assert (await adapter.balance(book.book_id, bank.account_id)).balance_minor == 14000
    reversal_id = uuid4()
    arguments = dict(
        posting_id=reversal_id,
        effective_date=date(2026, 1, 3),
        description="Reverse receipt",
        reference="client-correction-1",
    )
    await adapter.reverse(book.book_id, receipt.posting_id, **arguments)
    assert (
        await adapter.reverse(book.book_id, receipt.posting_id, **arguments)
    ).replayed
    assert (await adapter.balance(book.book_id, bank.account_id)).balance_minor == 10000
    assert (
        await adapter.balance(book.book_id, bank.account_id, as_of=date(2026, 1, 2))
    ).balance_minor == 14000
    assert await adapter.get_posting(book.book_id, receipt.posting_id) == original

    page = await adapter.ledger(book.book_id, account_id=bank.account_id, limit=2)
    assert len(page.items) == 2 and page.next_cursor is not None
    last = await adapter.ledger(
        book.book_id, account_id=bank.account_id, limit=2, cursor=page.next_cursor
    )
    assert len(last.items) == 1 and last.next_cursor is None
