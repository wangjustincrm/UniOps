"""The highest sequence ever issued per claim-number prefix (ISS-0328).

Claim numbers were MAX(existing) + 1, so deleting the newest claim of the day
(Portal Data Maintenance, or a Travel Application deleted on its page) handed
its number to the next claim: EXP-20261204-0004 was issued twice on 2026-12-04.
A prefix listed here never goes backwards
(crud._numbering.next_number_never_reused; OA.md: numbers are never reused).

Same idea as epms-api's document_counters, but expense-api's own table, so
neither service's migrations depend on the other's.
"""
from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class ExpenseNumberCounter(Base):
    __tablename__ = "expense_number_counters"

    prefix: Mapped[str] = mapped_column(String(60), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False)
