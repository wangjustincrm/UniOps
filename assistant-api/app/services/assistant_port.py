"""The one way the assistant gets data: each module's /assistant-data, under the caller's
own token (split step 3.8, 2026-11-25).

The same calls and the same errors as epms-api's services/assistant_port, which the code
here was written against; only the in-process port is gone. Nothing here decides
visibility: that stays with whoever owns the data.

  * QueryRejected (the planner reads the reason and retries) and QueryTimedOut.
  * A permission refusal is part of the reply ("denied").
  * A module that cannot be reached is DataUnavailable, a 503 like the model being
    unavailable — except where leaving its part out is the honest answer (schema,
    rule_book, rules), where it is left out and said. EPMS is one of them: with it down
    the others' questions are answered.

Two things are this service's own and are read and written here: the marked questions
and what each model call cost.
"""
import asyncio
import json
import logging
import time
import uuid
from typing import Any, Protocol

import httpx
from fastapi import HTTPException
from sqlalchemy import select
from uniops_assistant_query import engine as cq
from uniops_assistant_query.answers import Refused, plain
from uniops_assistant_query.rules import merged

from app.core import ontology
from app.core.config import settings
from app.core.ontology import REGISTRY

log = logging.getLogger(__name__)

QueryRejected = cq.QueryRejected
QueryTimedOut = cq.QueryTimedOut


class DataUnavailable(HTTPException):
    """A module that should have answered could not be reached."""

    def __init__(self, *modules: str):
        super().__init__(status_code=503, detail=f"{', '.join(modules)} data could not be read just now")
        self.modules = list(modules)


class DataPort(Protocol):
    async def query(self, request: dict) -> dict:
        """One controlled query. Raises QueryRejected, QueryTimedOut."""

    async def query_many(self, requests: list[dict]) -> list[dict]:
        """Queries that do not depend on each other, answered in their order."""

    async def ask(self, name: str, /, **args: Any) -> Any:
        """One of the answers a module serves by name."""

    async def near_numbers(self, entity: str, field: str, typed: str) -> list[str]:
        """Real document numbers close to `typed`, visible to the caller."""

    async def abandon(self) -> None:
        """Nothing more can be read through what a timed-out query left behind."""


# The modules that define entities.
_DATA_MODULES = ("epms", "finance", "mrp", "mdm", "budget")

# Answers EPMS does not serve.
_ANSWERED_BY = {"plan": "mrp", "producible": "mrp",
                "budget_variance": "budget", "account_balance": "budget", "report_lineage": "budget",
                "payment_records": "finance",
                # Exchange rates for a CAD conversion (AST-055), Finance's own lookup.
                "fx_rates": "finance",
                # Only OA's guide fills cards itself (oa_guide).
                "rules_filled": "oa",
                # OA's Expense Config for the OA calculations (AST-067).
                "oa_policy": "oa",
                # The active custom forms and one form's own chain (AST-OI-12).
                "custom_forms": "oa", "custom_form_process": "oa"}
# Approval chains OA tells itself (EPMS the others: both from the approval engine).
_OA_PROCESSES = ("exp", "mil", "trv", "tra", "cfm")
# Rule areas another module than EPMS states.
_RULES_OF = {"oa": "oa"}

# Queries of one question sent at the same time. More made it slower, not faster
# (24/11: 15 at once 298-593 ms, 8 at a time 124-352).
_AT_ONCE = 8
# Shorter than the server's keep-alive (uvicorn: 5 s), or a request can go out on
# a connection the server is just closing.
_KEEPALIVE_SECONDS = 2
# Longer than the engine's own limit, so the module's answer decides.
_TIMEOUT = httpx.Timeout(cq.STATEMENT_TIMEOUT_MS / 1000 + 5, connect=2.0)
# What every question starts with (who asks, what may be queried, the rule book, the
# definitions) is quick or not waited for: one module that hangs, rather than being
# down, must not hold up the questions that have nothing to do with it.
_QUICK_TIMEOUT = httpx.Timeout(3.0, connect=2.0)
_QUICK_ANSWERS = ("caller", "rule_book")
# A rule card: no more than the text and a few settings.
_LIGHT_TIMEOUT = httpx.Timeout(8.0, connect=2.0)
_LIGHT_ANSWERS = ("rules_filled", "rule_says", "rule_values")
# An answer may take several queries and calls to the approval engine.
_ANSWER_TIMEOUT = httpx.Timeout(30.0, connect=2.0)
_EXPORT_TIMEOUT = httpx.Timeout(60.0, connect=2.0)
# How long definitions are kept: they change when a service is deployed.
_KEPT_SECONDS = 300
_PARTIAL_KEPT_SECONDS = 30
# How long a module is not tried again: it refused the connection; it did not answer one
# of the quick reads in time. A single slow query marks nothing.
_DOWN_SECONDS = 5
_HUNG_SECONDS = 15
_down_until: dict[str, float] = {}


def _base(module: str) -> str:
    return {
        "epms": f"{settings.EPMS_API_URL}/api/v1",
        "budget": f"{settings.BUDGET_API_URL}/api/v1",
        "mrp": f"{settings.MRP_API_URL}/api/v1",
        "finance": f"{settings.FINANCE_API_URL}/finance/v1",
        "mdm": f"{settings.MDM_API_URL}/mdm/v1",
        "oa": f"{settings.EXPENSE_API_URL}/api/v1",
    }[module]


_client: httpx.AsyncClient | None = None


def client() -> httpx.AsyncClient:
    """One client for the process, so connections are kept between questions."""
    global _client
    if _client is None or _client.is_closed:
        _client = httpx.AsyncClient(timeout=_TIMEOUT, limits=httpx.Limits(
            max_keepalive_connections=20, keepalive_expiry=_KEEPALIVE_SECONDS))
    return _client


def local_rule_book() -> dict:
    """There is none in this process (rule_book.refresh reads the served one)."""
    raise DataUnavailable("rule book")


# ── Which module serves which entity ─────────────────────────────────────────

_owners: dict[str, str] = {}
_read_at = 0.0
_complete = False


def owners() -> dict[str, str]:
    return _owners


async def refresh(port: "HttpPort", again: bool = False) -> None:
    """Read the modules' definitions again when they are old — at the start of a request.
    A module that cannot be reached keeps what it last defined. `again`: whatever their age."""
    global _owners, _read_at, _complete
    if not again and _read_at and time.monotonic() - _read_at < (_KEPT_SECONDS if _complete else _PARTIAL_KEPT_SECONDS):
        return

    async def part(module: str):
        try:
            return module, (await port._send("GET", module, "definitions", _QUICK_TIMEOUT))["entities"]
        except (DataUnavailable, QueryTimedOut):
            log.warning("assistant | %s could not define its entities", module)
            return module, None
    read = dict(await asyncio.gather(*(part(m) for m in _DATA_MODULES)))
    _owners = ontology.install({m: raw for m, raw in read.items() if raw is not None})
    if not _owners:
        raise DataUnavailable(*_DATA_MODULES)
    _read_at, _complete = time.monotonic(), None not in read.values()


class HttpPort:
    def __init__(self, db, scope: dict | None = None, user: dict | None = None, token: str | None = None):
        # `scope` is the in-process port's: here every module works out its own.
        self._db, self._user, self._token = db, user, token

    async def _send(self, method: str, module: str, path: str, timeout=_TIMEOUT, **kw) -> Any:
        if not self._token or time.monotonic() < _down_until.get(module, 0.0):
            raise DataUnavailable(module)
        for attempt in (1, 2):
            try:
                r = await client().request(method, f"{_base(module)}/assistant-data/{path}",
                                           headers={"Authorization": f"Bearer {self._token}"},
                                           timeout=timeout, **kw)
                break
            except httpx.ReadTimeout as exc:
                if timeout is _QUICK_TIMEOUT:
                    _down_until[module] = time.monotonic() + _HUNG_SECONDS
                    raise DataUnavailable(module) from exc
                raise QueryTimedOut(str(exc)) from exc
            except (httpx.ReadError, httpx.RemoteProtocolError) as exc:
                # A kept connection closed under us. Reading is safe to repeat, once.
                if attempt == 2:
                    raise DataUnavailable(module) from exc
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                # A question asks a module several times: wait for it once.
                _down_until[module] = time.monotonic() + _DOWN_SECONDS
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

    # ── Queries ──────────────────────────────────────────────────────────────

    async def _run(self, path: str, request: dict, timeout=_TIMEOUT) -> dict:
        module = owners().get(request.get("entity"))
        if module is None:
            raise QueryRejected(f"Unknown entity '{request.get('entity')}'.")
        return await self._send("POST", module, path, timeout, json=plain(request))

    async def query(self, request: dict) -> dict:
        return await self._run("query", request)

    async def export(self, request: dict) -> dict:
        """The query in full, for a workbook."""
        return await self._run("export", request, _EXPORT_TIMEOUT)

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
            return await self._send("POST", module, "near-numbers",
                                    json={"entity": entity, "field": field, "typed": typed})
        except (DataUnavailable, QueryRejected, QueryTimedOut):
            return []       # a suggestion must never cost the answer

    async def abandon(self) -> None:
        """The timed-out query ran in its module: there is nothing of ours to undo."""

    # ── Answers by name ──────────────────────────────────────────────────────

    async def ask(self, name: str, /, **args: Any) -> Any:
        own = getattr(self, f"_own_{name}", None)
        if own is not None:
            return await own(**args)
        if name == "process" and args.get("doc_type") in _OA_PROCESSES:
            return await self._answer("oa", name, args)
        return await self._answer(_ANSWERED_BY.get(name, "epms"), name, args)

    async def _answer(self, module: str, name: str, args: dict) -> Any:
        try:
            timeout = (_QUICK_TIMEOUT if name in _QUICK_ANSWERS else
                       _LIGHT_TIMEOUT if name in _LIGHT_ANSWERS else _ANSWER_TIMEOUT)
            return await self._send("POST", module, f"answer/{name}", timeout, json=plain(args))
        except QueryRejected as exc:
            # 422 here: the arguments were refused, as LookupError in process.
            raise Refused(str(exc)) from exc
        except QueryTimedOut as exc:
            raise DataUnavailable(module) from exc

    async def _own_schema(self, app: str | None = None) -> dict:
        """What the caller may query, each module's own part, in the registry's order.
        A module that cannot be reached is left out, and named: its data is not offered."""
        async def part(module: str) -> list[dict]:
            try:
                return (await self._send("GET", module, "schema", _QUICK_TIMEOUT,
                                         params={"app": app} if app else None))["entities"]
            except (DataUnavailable, QueryTimedOut):
                log.warning("assistant | %s could not say what may be queried there", module)
                missing.append(module)
                return []
        missing: list[str] = []
        parts = await asyncio.gather(*(part(m) for m in _DATA_MODULES))
        if any(e["name"] not in REGISTRY for p in parts for e in p):
            # A module back since the definitions were read, or with something new.
            await refresh(self, again=True)
        order = {name: n for n, name in enumerate(REGISTRY)}
        return {"entities": sorted((e for p in parts for e in p if e["name"] in order),
                                   key=lambda e: order[e["name"]]),
                **({"unavailable": sorted(missing)} if missing else {})}

    async def _own_rule_book(self) -> dict:
        """Every module's part of the rule book as one, and whose part is missing."""
        books, missing = [], []
        for module in ("epms", *dict.fromkeys(_RULES_OF.values())):
            try:
                book = await self._answer(module, "rule_book", {})
            except DataUnavailable:
                log.warning("assistant | %s could not give its part of the rule book", module)
                missing.append(module)
                continue
            # EPMS still has a copy of what another module states.
            books.append({part: [x for x in rows if module != "epms" or x["area"] not in _RULES_OF]
                          for part, rows in book.items()})
        if not books:
            raise DataUnavailable(*missing)
        return {**merged(books), **({"missing": missing} if missing else {})}

    async def _own_rules(self, areas: list[str]) -> dict:
        """explain_rules: each area from the module that states it, in the order asked."""
        asked: dict[str, list[str]] = {}
        for area in dict.fromkeys(areas):
            asked.setdefault(_RULES_OF.get(area, "epms"), []).append(area)
        found, unavailable, down = {}, [], []
        for module, its in asked.items():
            try:
                said = await self._answer(module, "rules", {"areas": its})
            except DataUnavailable:
                down.append(module)
                unavailable += [f"{area}: the rules could not be read" for area in its]
                continue
            found.update((a["area"], a) for a in said["areas"])
            unavailable += said["unavailable"]
        if down and not found:
            raise DataUnavailable(*down)
        return {"areas": [found[a] for a in dict.fromkeys(areas) if a in found], "unavailable": unavailable}

    # ── This service's own ───────────────────────────────────────────────────

    async def _own_marked(self) -> list[str]:
        """The caller's own marked questions, newest first — the Marked list's order
        (assistant_saved._list)."""
        from app.models.assistant_saved_question import AssistantSavedQuestion

        sub = (self._user or {}).get("sub")
        if not sub:
            return []
        rows = (await self._db.execute(
            select(AssistantSavedQuestion.question)
            .where(AssistantSavedQuestion.user_id == uuid.UUID(str(sub)))
            .order_by(AssistantSavedQuestion.created_at.desc()))).scalars().all()
        return list(rows)

    async def _own_record_usage(self, user_id, stage: str, model: str, usage: dict) -> None:
        """What one model call cost, on a session of its own (see assistant_llm.record_usage)."""
        from app.db.session import AsyncSessionLocal
        from app.models.assistant_usage import AssistantUsage

        async with AsyncSessionLocal() as own:
            own.add(AssistantUsage(
                user_id=uuid.UUID(str(user_id)) if user_id else None, stage=stage, model=model,
                input_tokens=usage.get("input_tokens", 0) or 0,
                output_tokens=usage.get("output_tokens", 0) or 0,
                cache_read_tokens=usage.get("cache_read_input_tokens", 0) or 0))
            await own.commit()


def of(db, scope: dict | None = None, user: dict | None = None, token: str | None = None) -> DataPort:
    """The port for this request."""
    return HttpPort(db, scope, user, token)
