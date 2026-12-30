"""The highest sequence ever issued per document-number prefix (ISS-0334).

AP / AR / RCP / BP / VC / JV numbers were MAX(existing) + 1, so deleting the
newest document of the day (or period, for JV) handed its number to the next
one. A prefix listed here never goes backwards (uniops_numbering.next_number;
Cassie 2026-12-07: a number, once issued, is never reused).

Same idea as epms-api's document_counters and expense-api's
expense_number_counters, but finance-api's own table, so no service's
migrations depend on another's. No rows are seeded: numbers issued before this
table existed are protected only while their documents still exist.
"""
from sqlalchemy import Integer, String
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


class FinanceNumberCounter(Base):
    __tablename__ = "finance_number_counters"

    prefix: Mapped[str] = mapped_column(String(60), primary_key=True)
    last_value: Mapped[int] = mapped_column(Integer, nullable=False)
