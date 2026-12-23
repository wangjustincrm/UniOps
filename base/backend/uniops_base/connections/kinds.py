"""What kinds of connection a module has (docs/design/connections.md §4) and what a Test answers.

    SFTP = sftp_kind(gateway=FakeSftp(), environ=os.environ, prefix="DEMO", run=list_read_folder)
    connections_module(connection_model=Connection, run_model=JobRun, kinds=(SFTP,), prefix="DEMO", environ=…)

A kind is the module's code: its required fields and rules (`check`), the server variables its secret name stands
for, its Test (reads only) and its run (one scheduled or manual run). What every kind shares is the base's: the
secret by NAME (`secret_name_rule`), the steps a Test answers in, the latch on a refused login, the words of an error
(`readable`: never the library's or the remote server's text, never the secret)."""
from __future__ import annotations

import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from uniops_base.errors import InvalidInput
from uniops_base.jobs import RunSummary

OK, FAILED, NOT_TRIED = "ok", "failed", "not_tried"


@dataclass
class Step:
    """One line of a Test's answer: what was checked, and how it went, in plain words."""
    key: str  # "secret", "host", "host_key", "login", "folder"
    label: str  # "The secret is set on this server"
    state: str  # OK | FAILED | NOT_TRIED
    text: str = ""


@dataclass
class SeenKey:
    """The host key the server showed this Test (public: a fingerprint to compare with the partner's)."""
    line: str
    fingerprint: str
    pinned: bool
    matches: bool


@dataclass
class TestResult:
    steps: list[Step] = field(default_factory=list)
    host_key: SeenKey | None = None
    # the server refused the login: the service latches the connection (no other login until a manager clears it)
    login_refused: str | None = None

    @property
    def ok(self) -> bool:
        return bool(self.steps) and all(s.state == OK for s in self.steps)

    def add(self, key: str, label: str, state: str, text: str = "") -> bool:
        self.steps.append(Step(key, label, state, text))
        return state == OK


def secret_name_rule(prefix: str) -> re.Pattern[str]:
    """A connection's secret NAME: `<PREFIX>_SECRET_CONN_…` (capitals, digits and _). Not any variable: a name like
    the database's URL, the signing key or another feature's secret (`<PREFIX>_SECRET_SMTP`) would have the app send
    that value to an outside host as a password."""
    return re.compile(rf"{re.escape(prefix)}_SECRET_CONN_[A-Z0-9_]+")


def secret_name_help(prefix: str) -> str:
    return (f"The name of a server variable that starts with {prefix}_SECRET_CONN_ (capitals, digits and _). Only a "
            "name: the password itself is set on the server, never here.")


def check_secret_name(prefix: str, name: str | None) -> None:
    if name is None or name == "":
        return
    if len(name) > 120 or not secret_name_rule(prefix).fullmatch(name):
        # the rule, never a value: what was typed is not repeated either (someone may paste a password here)
        raise InvalidInput("connection.secret_name", secret_name_help(prefix), {"field": "secret_name"})


def _default_readable(e: BaseException) -> str:
    return f"The connection failed ({type(e).__name__})."


def _the_name(secret_name: str) -> list[str]:
    return [secret_name]


@dataclass(frozen=True)
class ConnectionKind:
    name: str  # "SFTP": the stored kind
    label: str  # "SFTP server"
    # the kind's own fields on the form (besides name, kind, schedule and active)
    fields: tuple[str, ...]
    required: tuple[str, ...]
    test: Callable[[Any], Awaitable[TestResult]]  # (the connection) → what a Test answers; reads only
    run: Callable[[Any, Any], Awaitable[RunSummary]]  # (the connection, the run) → one run's summary
    check: Callable[[Mapping[str, Any]], None] = lambda _values: None  # raises a field error in plain words
    secret_variables: Callable[[str], list[str]] = _the_name
    readable: Callable[[BaseException], str] = _default_readable
    # a refused login (latched: no further login until a manager clears it)
    auth_failed: tuple[type[BaseException], ...] = ()
    # turning Write on: the module's gate (raise to refuse); None: none
    on_write_on: Callable[[Any, Any], Awaitable[None]] | None = None
    default_minutes: int = 15
    # the server's host key, read without a login (a kind that pins one: Pin this key reads it again)
    host_key: Callable[[Any], Awaitable[Any]] | None = None

    def __post_init__(self) -> None:
        if not re.fullmatch(r"[A-Z][A-Z0-9_]{0,39}", self.name):
            raise ValueError(f"connection kind {self.name!r}: its name is capitals, digits and _ (at most 40)")
        unknown = set(self.required) - set(self.fields)
        if unknown:
            raise ValueError(f"connection kind {self.name}: required {sorted(unknown)} are not among its fields")

    def check_values(self, values: Mapping[str, Any]) -> None:
        for f in self.required:
            if values.get(f) in (None, ""):
                raise InvalidInput("connection.field_required", f"{f} is required for {self.label}", {"field": f})
        self.check(values)


__all__ = ["FAILED", "NOT_TRIED", "OK", "ConnectionKind", "SeenKey", "Step", "TestResult", "check_secret_name",
           "secret_name_help", "secret_name_rule"]
