"""SFTP (phase 2 gap 6, ported from the first module's integration): the gateway protocol, an in-memory fake for tests
and non-production stacks, what the outbound guard (guard.py) needs to know — which methods write (and their switch),
which read, the write rules and the "would have written" summary — and the real asyncssh gateway.

The real gateway refuses before any network traffic unless the host is in the stack's allow-list
(`<PREFIX>_SFTP_ALLOWED_HOSTS`, fail closed), the connection's host key is pinned (no trust on first use) and its secret
is present in the environment, read at call time. A refused login is `SftpAuthFailed` (the module latches the connection on it);
everything else is an ordinary failure.

The connection is the module's own record (host, port, username, secret_name, host_key, can_write and its folders); the
gateway reads only what it needs, by attribute. Writes, through the guard: the connection's Write tick, the right folder
(a put only into the write folder; a move only from the read folder into its archive or error folder; a delete only in
the read folder) and the host in `<PREFIX>_SFTP_WRITE_HOSTS`, read at call time.

Runtime need: asyncssh reads the local user name before it connects (LOGNAME / USER, or a passwd entry for the
process's uid); a container running as a bare uid sets one of them.

Changed from the original: the summary's file digest is an HMAC under a per-process key (as email.py's), not a plain
SHA-256 a reader could match against a known file; the settings' names are the module's (`prefix`), not fixed.
"""
from __future__ import annotations

import hashlib
import hmac
import posixpath
import secrets
import stat
from collections.abc import AsyncIterator, Callable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol

from uniops_base.guard import Refused, Suppressed


@dataclass(frozen=True)
class RemoteFile:
    path: str
    name: str
    size: int
    modified_at: datetime | None = None


@dataclass(frozen=True)
class HostKey:
    """A server's public host key as pinned (`line`) and as shown (`fingerprint`)."""
    line: str
    fingerprint: str


@dataclass(frozen=True)
class FolderCheck:
    folder: str
    ok: bool
    files: int | None = None
    error: str | None = None


class SftpError(Exception):
    """An SFTP call that did not happen or did not succeed."""


class SftpAuthFailed(SftpError):
    """The server refused the login. The module latches the connection on it (no retry with the same password)."""


class SftpRefused(SftpError):
    """Refused before connecting: host not allowed, no pinned key, no secret."""


class SftpHostKeyMismatch(SftpError):
    """The server presented a host key other than the pinned one."""


def readable(e: BaseException) -> str:
    """A short message for a person (the connection test, the log line of a
    failed listing). Never the library's raw text: it can be long, cryptic or
    carry what the server answered."""
    import asyncio
    import socket

    import asyncssh

    if isinstance(e, SftpRefused):
        return str(e)  # our own text: not allowed / not pinned / no secret
    if isinstance(e, SftpAuthFailed):
        return "The server refused the login: check the user name and the password in the server environment."
    if isinstance(e, SftpHostKeyMismatch):
        return ("The server presented a different host key than the pinned one. Do not pin the new key unless "
                "the partner confirms it changed.")
    if isinstance(e, (TimeoutError, asyncio.TimeoutError)):
        return "The server did not answer in time."
    if isinstance(e, ConnectionRefusedError):
        return "The server refused the connection on that port."
    if isinstance(e, socket.gaierror):
        return "The host name could not be found."
    if isinstance(e, asyncssh.SFTPNoSuchFile):
        return "Folder not found."
    if isinstance(e, asyncssh.SFTPPermissionDenied):
        return "Permission denied on that folder."
    if isinstance(e, (asyncssh.Error, ConnectionResetError, EOFError)):
        return "The server did not answer as an SFTP server on that port."
    return f"The connection failed ({type(e).__name__})."


class SftpGateway(Protocol):
    # `conn` is whatever connection record the business code keeps (host,
    # credentials, its Read / Write ticks); the gateway only reads what it needs.
    async def list(self, conn: Any, folder: str) -> list[RemoteFile]: ...
    # `limit`: read at most limit + 1 bytes (a caller that caps a file's size learns it is over without the rest)
    async def get(self, conn: Any, path: str, limit: int | None = None) -> bytes: ...
    async def put(self, conn: Any, folder: str, name: str, data: bytes) -> None: ...
    async def move(self, conn: Any, src: str, dst: str) -> None: ...
    async def delete(self, conn: Any, path: str) -> None: ...
    # The connection test: reads only.
    async def host_key(self, conn: Any) -> HostKey: ...
    async def check(self, conn: Any, folders: list[str]) -> list[FolderCheck]: ...


WRITES = ("put", "move", "delete")
READS = ("list", "get", "host_key", "check")


def guarded(switch: str) -> dict[str, str]:
    """The guard's write map: every SFTP write behind `switch`."""
    return {m: switch for m in WRITES}


def write_on(method: str, args: tuple, kwargs: dict) -> str | None:  # noqa: ARG001
    """A write needs the connection's Write tick."""
    conn = args[0] if args else kwargs.get("conn")
    return None if getattr(conn, "can_write", False) else "writing is off for this connection"


def _folder(path: Any) -> str:
    return "/" + str(path or "").strip().strip("/")


def write_folder(conn: Any) -> str:
    """The folder a send puts its file in: the connection's write folder. With writing off the send
    is refused like a guard refusal (Suppressed: nothing left, a person decides), never a failure."""
    if not getattr(conn, "can_write", False):
        raise Suppressed(Refused("sftp", "put", "write tick", f"writing is off for connection {getattr(conn, 'name', '?')}: "
                                 "nothing was sent", {"connection": getattr(conn, "id", None)}))
    folder = getattr(conn, "outbound_folder", None)
    if not str(folder or "").strip("/ "):
        raise RuntimeError(f"connection {getattr(conn, 'name', '?')} has no write folder")
    return folder


def _where(method: str, args: tuple, kwargs: dict) -> str | None:
    """Belt and braces: a put only into the write folder; a move only from the read folder into its
    archive or error folder; a delete only in the read folder. Anything else is refused."""
    conn = args[0] if args else kwargs.get("conn")
    a = dict(zip({"put": ("conn", "folder"), "move": ("conn", "src", "dst"), "delete": ("conn", "path")}[method], args)) | kwargs
    read = _folder(getattr(conn, "inbound_folder", None))
    if method == "put":
        return None if _folder(a.get("folder")) == _folder(getattr(conn, "outbound_folder", None)) else "a put outside the write folder"
    if method == "move":
        src_dir, dst_dir = _folder(posixpath.dirname(str(a.get("src") or ""))), _folder(posixpath.dirname(str(a.get("dst") or "")))
        targets = {_folder(getattr(conn, f, None)) for f in ("processed_folder", "error_folder") if getattr(conn, f, None)}
        return None if src_dir == read and dst_dir in targets else "a move outside the read folder and its archive / error folders"
    return None if _folder(posixpath.dirname(str(a.get("path") or ""))) == read else "a delete outside the read folder"


def writes_allowed(settings: Any, attr: str = "sftp_write_hosts", name: str = "SFTP_WRITE_HOSTS") -> Callable[[str, tuple, dict], str | None]:
    """The guard's allow check for SFTP writes: the connection's Write tick, the right folder, AND its host listed in
    `settings.<attr>` (its setting's `name` in the refusal) — read at call time, so switching it off takes effect at once;
    empty = no write anywhere. Runs before any traffic."""
    def allow(method: str, args: tuple, kwargs: dict) -> str | None:
        reason = write_on(method, args, kwargs) or _where(method, args, kwargs)
        if reason:
            return reason
        conn = args[0] if args else kwargs.get("conn")
        host = (getattr(conn, "host", None) or "").strip().lower()
        if not host or host not in getattr(settings, attr):
            return f"host not in {name}"
        return None
    return allow


# The summary's digest key: new each process, so a digest says "the same file as that one" within a run and nothing
# about the content to anyone holding a candidate file (a plain SHA-256 would).
_DIGEST_KEY = secrets.token_bytes(32)


def _digest(data: bytes) -> str:
    return hmac.new(_DIGEST_KEY, bytes(data), hashlib.sha256).hexdigest()


def summary(method: str, args: tuple, kwargs: dict) -> dict[str, Any]:
    """The "would have written" record: never the file's bytes; its size and a keyed digest."""
    names = {"put": ("conn", "folder", "name", "data"), "move": ("conn", "src", "dst"), "delete": ("conn", "path")}
    a = dict(zip(names[method], args)) | kwargs
    conn = a.pop("conn", None)
    out: dict[str, Any] = {"connection": getattr(conn, "id", None), "can_write": getattr(conn, "can_write", None)}
    data = a.pop("data", None)
    if data is not None:
        out |= {"size": len(data), "hmac": _digest(data)}
    return out | {k: str(v) for k, v in a.items()}


class FakeSftp:
    """Records each call so tests can assert on what would have gone out."""

    def __init__(self, files: dict[str, bytes] | None = None) -> None:
        self.files: dict[str, bytes] = dict(files or {})  # full path → bytes
        # Remote modified times: per path, else one for all (old enough to be read).
        self.mtimes: dict[str, datetime] = {}
        self.default_mtime = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.calls: list[tuple[str, tuple]] = []
        # Optional failure injection: method name → exception to raise.
        self.fail: dict[str, BaseException] = {}

    def _call(self, name: str, *args: Any) -> None:
        self.calls.append((name, args))
        if name in self.fail:
            raise self.fail[name]

    async def list(self, conn: Any, folder: str) -> list[RemoteFile]:
        self._call("list", folder)
        prefix = folder.rstrip("/") + "/"
        return [
            RemoteFile(path=p, name=posixpath.basename(p), size=len(b), modified_at=self.mtimes.get(p, self.default_mtime))
            for p, b in sorted(self.files.items())
            if p.startswith(prefix) and "/" not in p[len(prefix):]
        ]

    async def host_key(self, conn: Any) -> HostKey:
        self._call("host_key")
        return HostKey("ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOYyzHbjnpUgsd3f+LSfKEJkQUehyBzwkRpZ0hBihPDh", "SHA256:fake")

    async def check(self, conn: Any, folders: list[str]) -> list[FolderCheck]:
        self._call("check", tuple(folders))
        return [FolderCheck(f, True, files=len([p for p in self.files if p.startswith(f.rstrip("/") + "/")])) for f in folders]

    async def get(self, conn: Any, path: str, limit: int | None = None) -> bytes:
        self._call("get", path)
        if path not in self.files:
            raise FileNotFoundError(path)
        data = self.files[path]
        return data if limit is None else data[:limit + 1]

    async def put(self, conn: Any, folder: str, name: str, data: bytes) -> None:
        self._call("put", folder, name, len(data))
        self.files[posixpath.join(folder, name)] = data

    async def move(self, conn: Any, src: str, dst: str) -> None:
        self._call("move", src, dst)
        self.files[dst] = self.files.pop(src)
        if src in self.mtimes:
            self.mtimes[dst] = self.mtimes.pop(src)

    async def delete(self, conn: Any, path: str) -> None:
        self._call("delete", path)
        self.files.pop(path, None)


class AsyncsshSftp:
    """The real gateway. One SSH connection per call: a pass makes a handful
    of calls per connection, and nothing is held open between cycles."""

    def __init__(self, *, allowed_hosts: frozenset[str], secret: Callable[[str], str | None],
                 connect_timeout: float = 20.0, hosts_setting: str = "SFTP_ALLOWED_HOSTS") -> None:
        self.allowed_hosts = frozenset(h.lower() for h in allowed_hosts)
        self.secret = secret
        self.connect_timeout = connect_timeout
        self.hosts_setting = hosts_setting

    def _allowed(self, conn: Any) -> str:
        host = (getattr(conn, "host", None) or "").strip()
        if not host or host.lower() not in self.allowed_hosts:
            raise SftpRefused(f"host {host!r} is not in {self.hosts_setting}")
        return host

    @asynccontextmanager
    async def _client(self, conn: Any) -> AsyncIterator[Any]:
        import asyncssh

        host = self._allowed(conn)
        if not getattr(conn, "host_key", None):
            raise SftpRefused("the connection's host key is not pinned; run the connection test and pin it")
        name = getattr(conn, "secret_name", None)
        password = self.secret(name) if name else None
        if not password:
            raise SftpRefused(f"secret {name!r} is not set on the server")
        try:
            key = asyncssh.import_public_key(conn.host_key)
        except (asyncssh.KeyImportError, ValueError) as e:
            raise SftpRefused(f"the pinned host key cannot be read: {e}") from e
        try:
            async with asyncssh.connect(
                host, port=getattr(conn, "port", None) or 22, username=conn.username, password=password,
                known_hosts=([key], [], []), client_keys=None, agent_path=None,
                connect_timeout=self.connect_timeout,
            ) as ssh, ssh.start_sftp_client() as sftp:
                yield sftp
        except asyncssh.PermissionDenied as e:
            raise SftpAuthFailed(f"login refused by {host}: {e.reason}") from e
        except asyncssh.HostKeyNotVerifiable as e:
            raise SftpHostKeyMismatch(f"{host} presented a host key other than the pinned one") from e

    async def list(self, conn: Any, folder: str) -> list[RemoteFile]:
        async with self._client(conn) as sftp:
            out = []
            for entry in await sftp.readdir(folder):
                a = entry.attrs
                if entry.filename in (".", "..") or a.permissions is None or not stat.S_ISREG(a.permissions):
                    continue
                out.append(RemoteFile(
                    path=posixpath.join(folder, entry.filename), name=entry.filename, size=int(a.size or 0),
                    modified_at=datetime.fromtimestamp(a.mtime, timezone.utc) if a.mtime is not None else None,
                ))
            return sorted(out, key=lambda f: (f.modified_at or datetime.min.replace(tzinfo=timezone.utc), f.name))

    async def get(self, conn: Any, path: str, limit: int | None = None) -> bytes:
        async with self._client(conn) as sftp, sftp.open(path, "rb") as f:
            return await f.read(-1 if limit is None else limit + 1)

    async def put(self, conn: Any, folder: str, name: str, data: bytes) -> None:
        async with self._client(conn) as sftp, sftp.open(posixpath.join(folder, name), "wb") as f:
            await f.write(data)

    async def move(self, conn: Any, src: str, dst: str) -> None:
        async with self._client(conn) as sftp:
            await sftp.rename(src, dst)

    async def delete(self, conn: Any, path: str) -> None:
        async with self._client(conn) as sftp:
            await sftp.remove(path)

    async def host_key(self, conn: Any) -> HostKey:
        """The key the server presents — read without logging in, so an
        admin can compare its fingerprint and pin it."""
        import asyncssh

        host = self._allowed(conn)
        key = await asyncssh.get_server_host_key(host, getattr(conn, "port", None) or 22)
        if key is None:
            raise SftpError(f"{host} presented no host key")
        return HostKey(key.export_public_key("openssh").decode().strip(), key.get_fingerprint("sha256"))

    async def check(self, conn: Any, folders: list[str]) -> list[FolderCheck]:
        """Lists each folder; creates, moves and deletes nothing."""
        out = []
        async with self._client(conn) as sftp:
            for folder in folders:
                try:
                    out.append(FolderCheck(folder, True, files=len([n for n in await sftp.listdir(folder) if n not in (".", "..")])))
                except Exception as e:  # noqa: BLE001 — one missing folder is a result, not a failure
                    out.append(FolderCheck(folder, False, error=readable(e)))
        return out


def hosts(env: Mapping[str, str], name: str) -> frozenset[str]:
    """A comma-separated host list from the environment, lower case; unset or empty: none (fail closed)."""
    return frozenset(h.strip().lower() for h in (env.get(name) or "").split(",") if h.strip())


def sftp_from_env(env: Mapping[str, str], prefix: str, *, connect_timeout: float = 20.0) -> AsyncsshSftp:
    """The real gateway as a module configures it: `<prefix>_SFTP_ALLOWED_HOSTS` (read at start: who may be reached at
    all), and each connection's secret from `env[<its secret_name>]` read at call time (never kept on the gateway)."""
    name = f"{prefix}_SFTP_ALLOWED_HOSTS"
    return AsyncsshSftp(allowed_hosts=hosts(env, name), secret=lambda secret_name: env.get(secret_name) or None,
                        connect_timeout=connect_timeout, hosts_setting=name)


__all__ = ["AsyncsshSftp", "FakeSftp", "FolderCheck", "HostKey", "READS", "RemoteFile", "SftpAuthFailed", "SftpError",
           "SftpGateway", "SftpHostKeyMismatch", "SftpRefused", "WRITES", "guarded", "hosts", "readable", "sftp_from_env",
           "summary", "write_folder", "write_on", "writes_allowed"]
