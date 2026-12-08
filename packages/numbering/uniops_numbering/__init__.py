"""Shared document-number allocation for UniOps backend services.

Document numbers are ``<prefix><zero-padded sequence>``, e.g. ``PO-719-2607-02``,
``PR-20260722-0003``, ``AP-20261208-0001``, ``JV-202612-0004``.

Rule (Cassie, 2026-12-07; ISS-0332 / 0333 / 0334, OA ISS-0328): a number, once
issued, is never issued again, not even after its document is deleted.
Cancelled documents keep their numbers.

How:
- The next sequence is one more than the HIGHER of
  (a) the largest all-digit tail of the documents that exist now under the
      prefix (NOT count(*): count lags the real max once a row is deleted and
      re-issues a taken number), and
  (b) the highest sequence this prefix ever issued, kept in the service's
      counter table (columns ``prefix`` primary key, ``last_value`` int).
- A transaction-scoped Postgres advisory lock on the prefix serialises
  allocators of the SAME prefix (in any service: the lock key is the prefix),
  so two requests cannot read the same max. It is released on commit /
  rollback, and the counter row is written in the same transaction: a failed
  create rolls the counter back with it, so no number is burned.

Each service passes its own counter model (epms-api ``document_counters``,
finance-api ``finance_number_counters``, expense-api
``expense_number_counters``), so no service's migrations depend on another's.
Do not copy this function into a service: import it from here.
"""
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

__all__ = ["next_number"]


async def next_number(db: AsyncSession, column, prefix: str, width: int, *, counter) -> str:
    """Return the next never-used number ``f"{prefix}{seq:0{width}d}"``.

    ``column``  the document's number column, e.g. ``PurchaseOrder.number``.
    ``counter`` the service's counter model (``prefix`` / ``last_value``).
    """
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(prefix))))
    rows = (await db.execute(
        select(column).where(column.like(f"{prefix}%"))
    )).scalars().all()
    plen = len(prefix)
    max_seq = max((int(n[plen:]) for n in rows if n[plen:].isdigit()), default=0)
    remembered = (await db.execute(
        select(counter.last_value).where(counter.prefix == prefix)
    )).scalar_one_or_none() or 0
    seq = max(max_seq, remembered) + 1
    await db.execute(
        insert(counter).values(prefix=prefix, last_value=seq)
        .on_conflict_do_update(index_elements=[counter.prefix],
                               set_={"last_value": seq}))
    return f"{prefix}{seq:0{width}d}"
