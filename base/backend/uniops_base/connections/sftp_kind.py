"""The SFTP kind (docs/design/connections.md §4–§5) on top of `uniops_base/sftp.py`.

    SFTP = sftp_kind(gateway=FakeSftp(), environ=os.environ, prefix="DEMO")      # or sftp_from_env(os.environ, "DEMO")

What is reached at all is the server's, never the app's: `<PREFIX>_SFTP_ALLOWED_HOSTS` (fail closed: unset = no host),
read at each call from the environment. A Test and a run check, before any network contact, that the secret is set
there (by its name), that the host is allowed and (a run) that a host key is pinned. Writes go through the guard
(`guard.py`): `<PREFIX>_SFTP_WRITES=1`, the connection's Write tick, the right folder and the host in
`<PREFIX>_SFTP_WRITE_HOSTS`; lists and reads pass.

Every error is `sftp.readable()`'s words, or the exception's type: never the library's or the server's own text."""
from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from uniops_base.connections.kinds import FAILED, NOT_TRIED, OK, ConnectionKind, SeenKey, TestResult
from uniops_base.connections.models import AFTER_READ, MOVE
from uniops_base.errors import InvalidInput
from uniops_base.guard import GuardedGateway
from uniops_base.jobs import RunSummary
from uniops_base.sftp import READS, SftpAuthFailed, SftpHostKeyMismatch, guarded, hosts, readable, summary, \
    writes_allowed

SFTP = "SFTP"
FIELDS = ("host", "port", "username", "secret_name", "host_key", "can_read", "can_write", "inbound_folder",
          "outbound_folder", "processed_folder", "error_folder", "after_read", "stable_seconds")
REQUIRED = ("host", "username", "secret_name")
_FOLDERS = ("inbound_folder", "processed_folder", "error_folder", "outbound_folder")
WRITES_SWITCH = "sftp_writes"


class NotStarted(Exception):
    """A run refused before any network contact; its text is the base's own words."""


def same_key(a: str | None, b: str | None) -> bool:
    """Host key lines compared on type and key (a trailing comment is ignored)."""
    return bool(a and b) and a.split()[:2] == b.split()[:2]


def _same_folder(a: Any, b: Any) -> bool:
    return "/" + str(a or "").strip().strip("/") == "/" + str(b or "").strip().strip("/")


def check_sftp(values: Mapping[str, Any]) -> None:
    """The first module's folder rules: reading has its folder (and its archive when files are moved after reading);
    writing has one folder, which is none of the reading ones."""
    if values.get("after_read") not in (None, *AFTER_READ):
        raise InvalidInput("connection.after_read", "after read is leave or move", {"field": "after_read"})
    if values.get("can_read") is not False and not values.get("inbound_folder"):  # unset: reading is on
        raise InvalidInput("connection.field_required", "a read folder is required to read this connection",
                           {"field": "inbound_folder"})
    if values.get("after_read") == MOVE and not values.get("processed_folder"):
        raise InvalidInput("connection.field_required", "an archive folder is required to move files after reading",
                           {"field": "processed_folder"})
    if values.get("can_write") and not values.get("outbound_folder"):
        raise InvalidInput("connection.field_required", "a write folder is required to write to this connection",
                           {"field": "outbound_folder"})
    for f in ("inbound_folder", "processed_folder", "error_folder"):
        if values.get(f) and values.get("outbound_folder") and _same_folder(values[f], values["outbound_folder"]):
            raise InvalidInput("connection.folder_is_write_folder",
                               "the read, archive and error folders must not be the write folder: the app would read "
                               "its own files back, or the partner would read what the app moved there", {"field": f})


class _Switches:
    """The guard's settings, read from the environment at each call: switching writing off takes effect at once."""

    def __init__(self, environ: Mapping[str, str], prefix: str) -> None:
        self._env, self._prefix = environ, prefix

    @property
    def sftp_writes(self) -> bool:
        return (self._env.get(f"{self._prefix}_SFTP_WRITES") or "").strip() == "1"

    @property
    def sftp_write_hosts(self) -> frozenset[str]:
        return hosts(self._env, f"{self._prefix}_SFTP_WRITE_HOSTS")


async def list_read_folder(conn: Any, run: Any, sftp: Any) -> RunSummary:  # noqa: ARG001
    """A run that reads nothing: how many files wait in the read folder (the demo's, until the file register)."""
    if not getattr(conn, "can_read", True) or not conn.inbound_folder:
        return RunSummary(counts={"text": "reading is off"})  # type: ignore[dict-item]
    files = await sftp.list(conn, conn.inbound_folder)
    n = len(files)
    return RunSummary(counts={"waiting": n, "text": f"{n} file{'s' if n != 1 else ''} waiting"})  # type: ignore[dict-item]


def sftp_kind(*, gateway: Any, environ: Mapping[str, str], prefix: str,
              run: Callable[[Any, Any, Any], Awaitable[RunSummary]] = list_read_folder,
              on_write_on: Callable[[Any, Any], Awaitable[None]] | None = None, default_minutes: int = 5,
              on_refused: Callable[..., Any] | None = None) -> ConnectionKind:
    """`gateway`: an SftpGateway (the fake, or `sftp_from_env`); `run(connection, run, guarded gateway)`: the
    module's run."""
    allowed_name = f"{prefix}_SFTP_ALLOWED_HOSTS"
    switches = _Switches(environ, prefix)
    sftp = GuardedGateway(gateway, settings=switches, guarded=guarded(WRITES_SWITCH), reads=READS, name="sftp",
                          allow=writes_allowed(switches, name=f"{prefix}_SFTP_WRITE_HOSTS"), summarise=summary,
                          on_refused=on_refused)

    def missing_secret(conn: Any) -> str | None:
        name = conn.secret_name
        if not name:
            return "No secret name is set on this connection."
        return None if environ.get(name) else f"The secret {name} is not set on this server."

    def host_not_allowed(conn: Any) -> str | None:
        host = (conn.host or "").strip().lower()
        if host and host in hosts(environ, allowed_name):
            return None
        return f"The host {host or '(none)'} is not in {allowed_name} on this server: it was not contacted."

    async def test(conn: Any) -> TestResult:
        r = TestResult()
        why = missing_secret(conn)
        if not r.add("secret", "The secret is set on this server", FAILED if why else OK, why or ""):
            return r
        why = host_not_allowed(conn)
        if not r.add("host", "The host is allowed on this server", FAILED if why else OK, why or ""):
            return r
        try:
            seen = await sftp.host_key(conn)
        except Exception as e:  # noqa: BLE001 — a Test reports, it does not fail
            r.add("host_key", "The server's host key is the pinned one", FAILED, readable(e))
            return r
        pinned, matches = bool(conn.host_key), same_key(conn.host_key, seen.line)
        r.host_key = SeenKey(line=seen.line, fingerprint=seen.fingerprint, pinned=pinned, matches=matches)
        if not pinned:
            r.add("host_key", "The server's host key is the pinned one", FAILED,
                  f"No host key is pinned yet. The server shows {seen.fingerprint}: compare it with the partner's, "
                  "then pin it.")
            return r
        if not matches:
            r.add("host_key", "The server's host key is the pinned one", FAILED, readable(SftpHostKeyMismatch()))
            return r
        r.add("host_key", "The server's host key is the pinned one", OK)
        if conn.auth_failed_at is not None:
            r.add("login", "The login", NOT_TRIED,
                  "Not tried: the last login was refused. A manager clears the login latch first, so repeated tests "
                  "cannot lock the account.")
            return r
        folders = [getattr(conn, f) for f in _FOLDERS if getattr(conn, f, None)]
        try:
            checks = await sftp.check(conn, folders)
        except SftpAuthFailed as e:
            r.login_refused = readable(e)
            r.add("login", "The login", FAILED, r.login_refused)
            return r
        except Exception as e:  # noqa: BLE001
            r.add("login", "The login", FAILED, readable(e))
            return r
        r.add("login", "The login", OK)
        for c in checks:  # a gateway's FolderCheck.error is readable()'s words (sftp.py)
            files = "" if c.files is None else f"{c.files} file{'s' if c.files != 1 else ''}"
            r.add("folder", f"Folder {c.folder}", OK if c.ok else FAILED, files if c.ok else (c.error or "Not readable."))
        return r

    async def run_(conn: Any, run_row: Any) -> RunSummary:
        why = missing_secret(conn) or host_not_allowed(conn) or (
            None if conn.host_key else "No host key is pinned: run the Test and pin it.")
        if why:
            raise NotStarted(why)
        return await run(conn, run_row, sftp)

    async def host_key(conn: Any) -> Any:
        why = host_not_allowed(conn)
        if why:
            raise NotStarted(why)
        return await sftp.host_key(conn)

    def words(e: BaseException) -> str:
        return str(e) if isinstance(e, NotStarted) else readable(e)

    return ConnectionKind(name=SFTP, label="SFTP server", fields=FIELDS, required=REQUIRED, test=test, run=run_,
                          check=check_sftp, readable=words, auth_failed=(SftpAuthFailed,), on_write_on=on_write_on,
                          default_minutes=default_minutes, host_key=host_key)


__all__ = ["FIELDS", "REQUIRED", "SFTP", "NotStarted", "check_sftp", "list_read_folder", "same_key", "sftp_kind"]
