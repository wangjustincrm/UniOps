"""The one way the assistant's brain gets data (split step 3.4, 2026-11-24).

The brain — the chat loop and the code that words an answer — moves to
assistant-api, which has no database. So it asks a port for data and never a
session. Two ports answer the same calls:

  * DirectPort — the functions in this process, with this request's session.
  * HttpPort   — each module's `/assistant-data`, under the caller's own token.

`settings.ASSISTANT_DATA_OVER_HTTP` picks one; it is off until every module
serves everything. Until then HttpPort sends controlled queries and the answers
EPMS serves remotely (assistant_answers, `remote=True`) over HTTP, and asks the
rest in process.

Two rules make the two interchangeable:

  * Plain data only, both ways. What comes back has been through JSON, exactly
    as it will be when it comes over HTTP, so nothing can work in process and
    break across services (a tuple, a date, a dict keyed by a number).
  * The same errors: QueryRejected (the planner reads the reason and retries)
    and QueryTimedOut. A permission refusal is part of the reply ("denied").
    A module that cannot be reached is DataUnavailable, a 503 like the model
    being unavailable.

The port decides nothing about visibility. That stays with whoever owns the data.
tests/test_assistant_boundary.py lists what the brain still reaches past it.
"""
import asyncio
import functools
import json
from typing import Any, Protocol

import httpx
import yaml
from fastapi import HTTPException
from uniops_assistant_query.answers import plain

from app.core.config import settings
from app.core.ontology import _ONTOLOGY_DIR, REGISTRY
from app.services import controlled_query as cq

QueryRejected = cq.QueryRejected
QueryTimedOut = cq.QueryTimedOut


class DataUnavailable(HTTPException):
    """A module that should have answered could not be reached."""

    def __init__(self, module: str):
        super().__init__(status_code=503, detail=f"{module} data could not be read just now")


class DataPort(Protocol):
    async def query(self, request: dict) -> dict:
        """One controlled query. Raises QueryRejected, QueryTimedOut."""

    async def query_many(self, requests: list[dict]) -> list[dict]:
        """Queries that do not depend on each other, answered in their order."""

    async def ask(self, name: str, /, **args: Any) -> Any:
        """One of the answers a module serves by name (assistant_answers.SERVED)."""

    async def near_numbers(self, entity: str, field: str, typed: str) -> list[str]:
        """Real document numbers close to `typed`, visible to the caller."""

    async def abandon(self) -> None:
        """Nothing more can be read through what a timed-out query left behind."""


class DirectPort:
    """The data, from this process: the caller's own session and scope."""

    def __init__(self, db, scope: dict | None, user: dict | None = None, token: str | None = None):
        self._db, self._scope, self._user, self._token = db, scope, user, token

    async def _seen_as(self) -> dict | None:
        """What the caller may see: worked out when first needed, once a request."""
        if self._scope is None and self._user is not None:
            from app.core.access_scope import build_scope

            self._scope = await build_scope(self._db, self._user)
        return self._scope

    async def query(self, request: dict) -> dict:
        return plain(await cq.execute(self._db, plain(request), await self._seen_as()))

    async def query_many(self, requests: list[dict]) -> list[dict]:
        # One session runs one statement at a time.
        return [await self.query(r) for r in requests]

    async def ask(self, name: str, /, **args: Any) -> Any:
        from app.services import assistant_answers

        serve = assistant_answers.SERVED[name]
        scope = await self._seen_as() if serve.scoped else None
        caller = assistant_answers.Caller(self._db, scope, self._user, self._token)
        return plain(await serve(caller, **plain(args)))

    async def near_numbers(self, entity: str, field: str, typed: str) -> list[str]:
        if entity not in REGISTRY:
            return []
        return plain(await cq.near_document_numbers(
            self._db, REGISTRY[entity], await self._seen_as(), field, typed))

    async def abandon(self) -> None:
        # The cancelled statement aborted the request's transaction (ISS-0052).
        await self._db.rollback()


# ── Over HTTP ────────────────────────────────────────────────────────────────

# Which module owns an ontology file's entities (the same split as the modules'
# own OWN_FILES).
_MODULE_OF_FILE = {"epms.yaml": "epms", "settings.yaml": "epms", "budget.yaml": "budget",
                   "finance.yaml": "finance", "mrp.yaml": "mrp", "mdm.yaml": "mdm"}

# Answers another module serves itself (its own /assistant-data/answer).
_ANSWERED_BY = {"plan": "mrp", "producible": "mrp",
                "budget_variance": "budget", "account_balance": "budget", "report_lineage": "budget",
                "payment_records": "finance"}

# Queries of one question sent at the same time. More made it slower, not faster
# (24/11: 15 at once 298-593 ms, 8 at a time 124-352).
_AT_ONCE = 8
# Shorter than the server's keep-alive (uvicorn: 5 s), or a request can go out on
# a connection the server is just closing.
_KEEPALIVE_SECONDS = 2
# Longer than the engine's own limit, so the module's answer decides.
_TIMEOUT = httpx.Timeout(cq.STATEMENT_TIMEOUT_MS / 1000 + 5, connect=2.0)
# An answer may take several queries and calls to the approval engine.
_ANSWER_TIMEOUT = httpx.Timeout(30.0, connect=2.0)


def _base(module: str) -> str:
    return {
        "epms": f"{settings.EPMS_SELF_URL}{settings.API_V1_PREFIX}",
        "budget": f"{settings.BUDGET_API_URL}/api/v1",
        "mrp": f"{settings.MRP_API_URL}/api/v1",
        "finance": f"{settings.FINANCE_API_URL}/finance/v1",
        "mdm": f"{settings.MDM_API_URL}/mdm/v1",
    }[module]


@functools.lru_cache(maxsize=None)
def owners() -> dict[str, str]:
    """Entity -> the module that serves it."""
    out: dict[str, str] = {}
    for name, module in _MODULE_OF_FILE.items():
        raw = yaml.safe_load((_ONTOLOGY_DIR / name).read_text(encoding="utf-8")) or {}
        out.update(dict.fromkeys(raw.get("entities") or {}, module))
    return out


_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    """One client for the process, so connections are kept between questions."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=_TIMEOUT, limits=httpx.Limits(
            max_keepalive_connections=20, keepalive_expiry=_KEEPALIVE_SECONDS))
    return _client


class HttpPort(DirectPort):
    """Controlled queries from each module's /assistant-data, and the answers EPMS
    serves remotely; the rest, for now, from this process."""

    async def _post(self, module: str, path: str, body: dict, timeout=_TIMEOUT) -> Any:
        if not self._token:
            raise DataUnavailable(module)
        for attempt in (1, 2):
            try:
                r = await client().post(f"{_base(module)}/assistant-data/{path}", json=body,
                                        headers={"Authorization": f"Bearer {self._token}"},
                                        timeout=timeout)
                break
            except httpx.ReadTimeout as exc:
                raise QueryTimedOut(str(exc)) from exc
            except (httpx.ReadError, httpx.RemoteProtocolError) as exc:
                # A kept connection closed under us. Reading is safe to repeat, once.
                if attempt == 2:
                    raise DataUnavailable(module) from exc
            except httpx.HTTPError as exc:
                raise DataUnavailable(module) from exc
        if r.status_code == 422:
            detail = r.json().get("detail")
            raise QueryRejected(detail if isinstance(detail, str) else json.dumps(detail))
        if r.status_code == 504:
            raise QueryTimedOut("the module's query timed out")
        if r.status_code != 200:
            raise DataUnavailable(module)
        return r.json()

    async def query(self, request: dict) -> dict:
        module = owners().get(request.get("entity"))
        if module is None:
            raise QueryRejected(f"Unknown entity '{request.get('entity')}'.")
        return await self._post(module, "query", plain(request))

    async def ask(self, name: str, /, **args: Any) -> Any:
        from app.services import assistant_answers

        module = _ANSWERED_BY.get(name, "epms" if assistant_answers.SERVED[name].remote else None)
        if module is None:
            return await super().ask(name, **args)
        try:
            return await self._post(module, f"answer/{name}", plain(args), _ANSWER_TIMEOUT)
        except QueryRejected as exc:
            # 422 here: the arguments were refused, as LookupError in process.
            raise LookupError(str(exc)) from exc
        except QueryTimedOut as exc:
            raise DataUnavailable(module) from exc

    async def query_many(self, requests: list[dict]) -> list[dict]:
        gate = asyncio.Semaphore(_AT_ONCE)

        async def one(request: dict) -> dict:
            async with gate:
                return await self.query(request)
        return list(await asyncio.gather(*(one(r) for r in requests)))

    async def near_numbers(self, entity: str, field: str, typed: str) -> list[str]:
        module = owners().get(entity)
        if module is None:
            return []
        try:
            return await self._post(module, "near-numbers",
                                    {"entity": entity, "field": field, "typed": typed})
        except (DataUnavailable, QueryRejected, QueryTimedOut):
            return []       # a suggestion must never cost the answer

    async def abandon(self) -> None:
        # The timed-out query ran in its module; only a session of ours needs undoing.
        if self._db is not None:
            await self._db.rollback()


def of(db, scope: dict | None = None, user: dict | None = None,
       token: str | None = None) -> DataPort:
    """The port for this request. `scope` only to fix it (tests); else it is the caller's own."""
    port = HttpPort if settings.ASSISTANT_DATA_OVER_HTTP else DirectPort
    return port(db, scope, user, token)
