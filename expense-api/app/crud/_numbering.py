"""Shared sequential document-number allocation (expense-api copy).

Claim numbers are ``<prefix><zero-padded sequence>`` — e.g. ``EXP-20260727-0001``,
``MIL-20260727-0001``. The sequence keys off the MAX existing tail, NOT ``count(*)``.

Why not count(*): when an earlier claim in the prefix window is deleted/renumbered,
``count()`` lags the real max tail, so ``count()+1`` regenerates an already-existing
number → UniqueViolation on claim_number's unique index. (Same defect fixed in
epms-api crud; kept as a per-service copy since services don't share a crud package.)

Concurrency: a transaction-scoped Postgres advisory lock on the prefix serializes
concurrent allocations for the SAME prefix, so two in-flight requests can't read the
same max and mint the same number. Different prefixes never contend; the lock
releases automatically on commit/rollback.
"""
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession


async def next_number(db: AsyncSession, column, prefix: str, width: int) -> str:
    # Serialize same-prefix allocators (transaction-scoped; auto-released on commit).
    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(prefix))))
    rows = (await db.execute(
        select(column).where(column.like(f"{prefix}%"))
    )).scalars().all()
    max_seq = 0
    plen = len(prefix)
    for n in rows:
        tail = n[plen:]
        if tail.isdigit():
            max_seq = max(max_seq, int(tail))
    return f"{prefix}{max_seq + 1:0{width}d}"


async def next_number_never_reused(db: AsyncSession, column, prefix: str, width: int) -> str:
    """next_number, except a number once issued is never issued again — not
    even after its claim is deleted (ISS-0328). Same advisory lock; the highest
    value ever issued per prefix is kept in expense_number_counters (seeded by
    migration 0015 from the claims and Data Maintenance's delete log, so
    numbers deleted before it existed stay retired too)."""
    from sqlalchemy.dialects.postgresql import insert

    from app.models.number_counter import ExpenseNumberCounter

    await db.execute(select(func.pg_advisory_xact_lock(func.hashtext(prefix))))
    rows = (await db.execute(
        select(column).where(column.like(f"{prefix}%"))
    )).scalars().all()
    plen = len(prefix)
    max_seq = max((int(n[plen:]) for n in rows if n[plen:].isdigit()), default=0)
    remembered = (await db.execute(
        select(ExpenseNumberCounter.last_value).where(ExpenseNumberCounter.prefix == prefix)
    )).scalar_one_or_none() or 0
    seq = max(max_seq, remembered) + 1
    await db.execute(
        insert(ExpenseNumberCounter).values(prefix=prefix, last_value=seq)
        .on_conflict_do_update(index_elements=[ExpenseNumberCounter.prefix],
                               set_={"last_value": seq}))
    return f"{prefix}{seq:0{width}d}"
