"""Golden capture of the assistant's chat behaviour (assistant split, step 3.1).

A pytest plugin, off unless asked for:

    ASSISTANT_GOLDEN=record pytest -p tests.assistant_golden tests/test_assistant_*.py ...
    ASSISTANT_GOLDEN=check  pytest -p tests.assistant_golden tests/test_assistant_*.py ...

While the existing tests run (with their own fake model), it records, per test:
  - every POST /assistant/chat: the request and the full JSON reply;
  - every call into app.services.assistant_llm (planner, narrators, ...): its
    name and arguments — i.e. the facts the code hands the model, which a fake
    narrator's canned text would otherwise hide.
`record` writes tests/snapshots/assistant_chat_golden.json; `check` compares
against it and fails the run, writing assistant_chat_golden.diff, if anything
differs. Moving the assistant must not change a single recorded event.

Random values are made repeatable per test (seeded from the test's id), and
what still differs between runs — uuids made outside uuid.uuid4's module
attribute, timestamps, today's date — is normalised before comparing. Nothing
here changes what the application or the tests check.

The whole run happens on one fixed day (CLOCK): a golden recorded on one day is
good on any other, so "days until expiry" or "the same period last year" do not
show up as differences tomorrow. The clock is SHIFTED, not stopped — it starts
at CLOCK and ticks — in both places that tell the time: Python's (time-machine)
and the test database's now(). Both or neither: the tests seed rows with one
and read them with the other. A shifted clock on both sides also keeps tokens,
created_at order and "n days ago" working as they do on a real day.
Needs: pip install time-machine==2.16.0
"""
import datetime as _dt
import difflib
import functools
import hashlib
import inspect
import itertools
import json
import os
import random
import re
import sys
import types
import uuid
from decimal import Decimal
from pathlib import Path

import httpx

MODE = os.getenv("ASSISTANT_GOLDEN", "")
GOLDEN = Path(os.getenv("ASSISTANT_GOLDEN_FILE",
                        Path(__file__).parent / "snapshots" / "assistant_chat_golden.json"))
DIFF = GOLDEN.with_suffix(".diff")

# Noon in the plant's zone, so UTC and the plant agree on the date all run long.
# A Monday in the middle of a month; the day the first golden was recorded.
CLOCK = _dt.datetime.fromisoformat(os.getenv("ASSISTANT_GOLDEN_CLOCK", "2026-11-23T17:00:00+00:00"))

_events: dict[str, list] = {}
_current: list | None = None


# ── one fixed day ─────────────────────────────────────────────────────────────

_DB_NOW = """
CREATE OR REPLACE FUNCTION public.now() RETURNS timestamptz LANGUAGE sql STABLE AS $f$
  SELECT pg_catalog.transaction_timestamp() + make_interval(
    secs => coalesce(nullif(current_setting('golden.offset_seconds', true), ''), '0')::float8)
$f$"""


def _fix_clock() -> None:
    import time_machine
    from sqlalchemy import event
    from sqlalchemy.engine import Engine

    offset = (CLOCK - _dt.datetime.now(_dt.timezone.utc)).total_seconds()
    time_machine.travel(CLOCK, tick=True).start()

    @event.listens_for(Engine, "connect")
    def _shift_db_clock(dbapi_connection, _record):
        # public.now() shadows pg_catalog's on this connection only (search_path
        # names pg_catalog last); column defaults created here bind to it. The
        # offset is a connection setting, so without this plugin it is 0.
        cur = dbapi_connection.cursor()
        try:
            cur.execute("SELECT current_database()")
            if "test" not in cur.fetchone()[0]:
                return              # never define anything outside a test database
            cur.execute("SELECT pg_advisory_xact_lock(815023)")
            cur.execute("SELECT to_regprocedure('public.now()') IS NULL")
            if cur.fetchone()[0]:
                cur.execute(_DB_NOW)
            cur.execute("SET search_path = public, pg_catalog")
            cur.execute(f"SET golden.offset_seconds = '{offset:.3f}'")
            dbapi_connection.commit()
        finally:
            cur.close()


# ── normalisation ─────────────────────────────────────────────────────────────

_UUID = re.compile(r"\b[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}\b", re.I)
# Seeded numbers carry uuid4().hex[:n] tags: "PR-CH-3fa2c1", "V-1a2b3c4d".
_HEX_TAG = re.compile(r"(?<![0-9A-Za-z])(?=[0-9a-f]*[a-f])(?=[0-9a-f]*[0-9])[0-9a-f]{6,32}(?![0-9A-Za-z])")
# Date-times to the minute or the second ("since 2026-11-23T16:59-05:00").
_ISO_TS = re.compile(r"\b\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:[+-]\d{2}:?\d{2}|Z)?(?![\d:])")


def _today_forms() -> list[str]:
    d = _dt.date.today()
    mon = d.strftime("%b").upper()
    return [d.isoformat(), d.strftime("%d/%m/%Y"), f"{d.year}-{mon}-{d.day:02d}",
            f"{d.year}-{mon}-{d.day}", f"{d.year}年{d.month}月{d.day}日"]


def _norm_str(s: str) -> str:
    s = _UUID.sub("<uuid>", s)
    s = _ISO_TS.sub("<ts>", s)
    for form in _today_forms():
        s = s.replace(form, "<today>")
    return _HEX_TAG.sub("<tag>", s)


def _norm(v):
    if isinstance(v, dict):
        return {str(_norm(k)): _norm(x) for k, x in v.items()}
    if isinstance(v, (list, tuple, set, frozenset)):
        return [_norm(x) for x in v]
    if isinstance(v, str):
        return _norm_str(v)
    if isinstance(v, (int, float, bool)) or v is None:
        return v
    if isinstance(v, Decimal):
        return str(v)
    if isinstance(v, (_dt.date, _dt.datetime)):
        return _norm_str(v.isoformat())
    return _norm_str(f"<{type(v).__name__}>" if callable(v) else str(v))


# A value this large (the planner's schema, ~20 KB, sent with every question)
# is recorded as a digest: any change still shows, without 10 MB of copies.
# A schema keeps its entity names in the clear, so a permission change is
# readable in the diff.
_LARGE = 8000


def _compact(v):
    text = json.dumps(v, ensure_ascii=False, sort_keys=True)
    if len(text) <= _LARGE:
        return v
    out = {"_digest": hashlib.sha256(text.encode()).hexdigest()[:16], "_size": len(text)}
    if isinstance(v, dict) and isinstance(v.get("entities"), list):
        out["entities"] = [e.get("name") for e in v["entities"] if isinstance(e, dict)]
    return out


def _event(kind: str, **data) -> None:
    if _current is not None:
        ev = _norm({"kind": kind, **data})
        for key in ("args", "kwargs", "request", "reply"):
            if isinstance(ev.get(key), list):
                ev[key] = [_compact(x) for x in ev[key]]
            elif isinstance(ev.get(key), dict):
                ev[key] = {k: _compact(x) for k, x in ev[key].items()}
        _current.append(ev)


# ── capture: chat requests ────────────────────────────────────────────────────

_orig_post = httpx.AsyncClient.post


async def _post(self, url, *args, **kwargs):
    r = await _orig_post(self, url, *args, **kwargs)
    if str(url).rstrip("/").endswith("/assistant/chat"):
        try:
            body = r.json()
        except Exception:  # noqa: BLE001 — record what came back, whatever it is
            body = r.text
        _event("chat", request=kwargs.get("json"), status=r.status_code, reply=body)
    return r


# ── capture: calls into the model layer ──────────────────────────────────────

# record_unrecorded: the usage bookkeeping ISS-0318 added, as record_usage.
_SKIP = {"record_usage", "record_unrecorded", "strip_markup"}


class _RecordingModule(types.ModuleType):
    """app.services.assistant_llm, with every public call logged. Attribute
    lookup goes through here at call time, so a test's own monkeypatched fake
    is logged too."""

    def __getattribute__(self, name):
        value = super().__getattribute__(name)
        if (_current is None or name.startswith("_") or name in _SKIP
                or not callable(value) or isinstance(value, type)
                or not (inspect.iscoroutinefunction(value) or getattr(value, "_golden_async", False))):
            return value

        async def logged(*args, **kwargs):
            _event("llm", fn=name, args=list(args), kwargs=kwargs)
            out = value(*args, **kwargs)
            return await out if inspect.isawaitable(out) else out
        return logged


# ── ties in the task list ─────────────────────────────────────────────────────

def _settle_task_ties() -> None:
    """The inbox orders by created_at alone, and the backfills make many tasks in
    one transaction — all with the same created_at — so the database may return
    those in any order. The guide shows the first 12 tasks, and the cut fell inside
    such a group: PO-S…A-0000 was in on one run and PO-S…B-0000 on the next.
    Only neighbours with the very same created_at are put in a fixed order; any
    other change to the list's order or contents still shows."""
    from app.crud import task as task_crud
    real = task_crud.get_for_role

    @functools.wraps(real)      # a test reads its source
    async def get_for_role(*args, **kwargs):
        tasks = await real(*args, **kwargs)
        return [t for _, tied in itertools.groupby(tasks, key=lambda t: t.created_at)
                for t in sorted(tied, key=lambda t: (t.document_number or "", t.type or "",
                                                     t.title or ""))]
    task_crud.get_for_role = get_for_role


def _install() -> None:
    _settle_task_ties()
    httpx.AsyncClient.post = _post
    import app.services.assistant_llm as llm  # noqa: F401 — import before swapping its class
    sys.modules["app.services.assistant_llm"].__class__ = _RecordingModule


# ── pytest hooks ──────────────────────────────────────────────────────────────

def pytest_configure(config):
    if MODE in ("record", "check"):
        _fix_clock()
        _install()


_orig_uuid4 = uuid.uuid4


def pytest_runtest_setup(item):
    """Each test's "random" values (uuid4 tags in seeded document numbers,
    random.* picks) repeat from run to run: seeded from the test's own id, so
    two runs of the same code record the same events. Different tests get
    different seeds, so values stay unique across the shared test database."""
    global _current
    if MODE:
        _current = _events.setdefault(item.nodeid, [])
        seed = int(hashlib.sha256(item.nodeid.encode()).hexdigest()[:16], 16)
        random.seed(seed)
        rng = random.Random(seed ^ 0x5EED)
        uuid.uuid4 = lambda: uuid.UUID(int=rng.getrandbits(128), version=4)


def pytest_runtest_teardown(item):
    global _current
    _current = None
    uuid.uuid4 = _orig_uuid4


def pytest_sessionfinish(session, exitstatus):
    if MODE == "record":
        data = {k: v for k, v in sorted(_events.items()) if v}
        GOLDEN.parent.mkdir(parents=True, exist_ok=True)
        GOLDEN.write_text(json.dumps(data, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                          encoding="utf-8")
        print(f"\nassistant golden: recorded {sum(map(len, data.values()))} events "
              f"from {len(data)} tests -> {GOLDEN}")
    elif MODE == "check":
        want = json.loads(GOLDEN.read_text(encoding="utf-8"))
        got = {k: v for k, v in _events.items() if v}
        lines: list[str] = []
        for test in sorted(set(want) | set(got)):
            a = json.dumps(want.get(test), ensure_ascii=False, indent=1, sort_keys=True).splitlines()
            b = json.dumps(got.get(test), ensure_ascii=False, indent=1, sort_keys=True).splitlines()
            if a != b:
                lines += [f"=== {test}"] + list(difflib.unified_diff(a, b, "golden", "now", n=2, lineterm=""))
        DIFF.write_text("\n".join(lines) + "\n", encoding="utf-8")
        changed = sum(1 for line in lines if line.startswith("=== "))
        print(f"\nassistant golden: {len(got)} tests compared, {changed} differ"
              + (f" — see {DIFF}" if changed else ""))
        if changed:
            session.exitstatus = 1
