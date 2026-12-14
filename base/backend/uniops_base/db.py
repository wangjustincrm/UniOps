"""Sessions of a module built on the base.

Every session's sync session is the data filter's (`data_filter.DataFilterSession`), so every statement — a request's,
a job's, a test's — goes through the same filter. A module makes its engine with `CONNECT_ARGS` and its session factory
with `SESSION_OPTIONS`; a session made without the class would skip the data filter."""
from sqlalchemy.ext.asyncio import AsyncSession

from uniops_base.data_filter import DataFilterSession


class BaseSession(AsyncSession):
    sync_session_class = DataFilterSession


# JIT off: list queries with computed columns (correlated subqueries) spent seconds in JIT compilation alone
# (a real list: 10.5 s → 0.37 s); short OLTP queries never gain from it.
CONNECT_ARGS = {"ssl": False, "server_settings": {"jit": "off"}}

SESSION_OPTIONS = {"class_": BaseSession, "expire_on_commit": False, "autoflush": False, "autocommit": False}
