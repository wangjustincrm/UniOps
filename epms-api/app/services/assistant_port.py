"""The one way the assistant's brain gets data (split step 3.4, 2026-11-24).

The brain — the chat loop and the code that words an answer — moves to
assistant-api, which has no database. So it asks a port for data and never a
session: here the port calls the same functions in this process (`DirectPort`,
the only one so far); once the modules serve everything, the same calls go to
their `/assistant-data` endpoints instead, under the caller's own token.

Two rules make the two interchangeable:

  * Plain data only, both ways. What comes back has been through JSON, exactly
    as it will be when it comes over HTTP, so nothing can work in process and
    break across services (a tuple, a date, a dict keyed by a number).
  * The same errors: QueryRejected (the planner reads the reason and retries)
    and QueryTimedOut. A permission refusal is part of the reply ("denied").

The port decides nothing about visibility. That stays with whoever owns the data.
tests/test_assistant_boundary.py lists what the brain still reaches past it.
"""
import json
from decimal import Decimal
from typing import Any, Protocol

from fastapi.encoders import jsonable_encoder

from app.core.ontology import REGISTRY
from app.services import controlled_query as cq

QueryRejected = cq.QueryRejected
QueryTimedOut = cq.QueryTimedOut


class DataPort(Protocol):
    async def query(self, request: dict) -> dict:
        """One controlled query. Raises QueryRejected, QueryTimedOut."""

    async def ask(self, name: str, /, **args: Any) -> Any:
        """One of the answers a module serves by name (assistant_answers.SERVED)."""

    async def near_numbers(self, entity: str, field: str, typed: str) -> list[str]:
        """Real document numbers close to `typed`, visible to the caller."""

    async def abandon(self) -> None:
        """Nothing more can be read through what a timed-out query left behind."""


def plain(value: Any) -> Any:
    """`value` as it reads after a trip over HTTP — money as text, as everywhere in UniOps."""
    return json.loads(json.dumps(jsonable_encoder(value, custom_encoder={Decimal: str})))


class DirectPort:
    """The data, from this process: the caller's own session and scope."""

    def __init__(self, db, scope: dict | None, user: dict | None = None, token: str | None = None):
        self._db, self._scope, self._user, self._token = db, scope, user, token

    async def query(self, request: dict) -> dict:
        return plain(await cq.execute(self._db, plain(request), self._scope))

    async def ask(self, name: str, /, **args: Any) -> Any:
        from app.services import assistant_answers

        caller = assistant_answers.Caller(self._db, self._scope, self._user, self._token)
        return plain(await assistant_answers.SERVED[name](caller, **plain(args)))

    async def near_numbers(self, entity: str, field: str, typed: str) -> list[str]:
        if entity not in REGISTRY:
            return []
        return plain(await cq.near_document_numbers(
            self._db, REGISTRY[entity], self._scope, field, typed))

    async def abandon(self) -> None:
        # The cancelled statement aborted the request's transaction (ISS-0052).
        await self._db.rollback()


def of(db, scope: dict | None = None, user: dict | None = None,
       token: str | None = None) -> DataPort:
    """The port for this request."""
    return DirectPort(db, scope, user, token)
