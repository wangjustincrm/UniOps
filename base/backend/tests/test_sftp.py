"""SFTP (phase 2 gap 6, uniops_base/sftp.py): the real asyncssh gateway against an SFTP server this test starts on
127.0.0.1 (asyncssh's own server, rooted in a temp folder; never a partner's host), the guard's write rules, the
"would have written" summary, and the in-memory fake. Each refusal has its admission beside it."""
from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass, replace

import asyncssh
import pytest
import pytest_asyncio

from uniops_base.guard import Suppressed
from uniops_base.sftp import (AsyncsshSftp, FakeSftp, SftpAuthFailed, SftpHostKeyMismatch, SftpRefused, hosts,
                              readable, sftp_from_env, summary, write_folder, writes_allowed)

USER, PASSWORD = "partner", "s3cret-test"


@dataclass(frozen=True)
class Conn:
    """What a module keeps per connection (the gateway reads these attributes only)."""
    host: str = "127.0.0.1"
    port: int = 22
    username: str = USER
    secret_name: str = "PARTNER_SFTP_SECRET"
    host_key: str | None = None
    can_write: bool = False
    id: int = 1
    name: str = "partner"
    inbound_folder: str = "/in"
    outbound_folder: str = "/out"
    processed_folder: str = "/processed"
    error_folder: str = "/error"


class _Server(asyncssh.SSHServer):
    def begin_auth(self, username: str) -> bool:  # noqa: ARG002
        return True

    def password_auth_supported(self) -> bool:
        return True

    def validate_password(self, username: str, password: str) -> bool:
        return username == USER and password == PASSWORD


@pytest.fixture(autouse=True)
def local_user(monkeypatch):
    """asyncssh asks for the local user name before it connects; the test container runs as a uid with none."""
    monkeypatch.setenv("LOGNAME", "uniops-test")


@pytest_asyncio.fixture
async def server(tmp_path):
    for d in ("in", "out", "processed", "error"):
        (tmp_path / d).mkdir()
    key = asyncssh.generate_private_key("ssh-ed25519")
    srv = await asyncssh.listen("127.0.0.1", 0, server_factory=_Server, server_host_keys=[key],
                                sftp_factory=lambda chan: asyncssh.SFTPServer(chan, chroot=str(tmp_path).encode()))
    port = srv.sockets[0].getsockname()[1]
    yield {"port": port, "key": key, "root": tmp_path,
           "pinned": Conn(port=port, host_key=key.export_public_key("openssh").decode().strip())}
    srv.close()
    await srv.wait_closed()


def gateway(allowed=frozenset({"127.0.0.1"}), password: str | None = PASSWORD) -> AsyncsshSftp:
    return AsyncsshSftp(allowed_hosts=allowed, secret=lambda name: password if name == "PARTNER_SFTP_SECRET" else None,
                        connect_timeout=5, hosts_setting="PARTNER_SFTP_ALLOWED_HOSTS")


# ── refused before any traffic ─────────────────────────────────────────────
async def test_fail_closed_host_list_unpinned_key_missing_secret_and_an_unreadable_key(server):
    pinned = server["pinned"]
    with pytest.raises(SftpRefused, match="not in PARTNER_SFTP_ALLOWED_HOSTS"):
        await gateway(allowed=frozenset()).list(pinned, "/in")                 # an empty list reaches nothing
    with pytest.raises(SftpRefused, match="not in PARTNER_SFTP_ALLOWED_HOSTS"):
        await gateway().list(replace(pinned, host="sftp.example.com"), "/in")
    with pytest.raises(SftpRefused, match="not pinned"):
        await gateway().list(replace(pinned, host_key=None), "/in")             # no trust on first use
    with pytest.raises(SftpRefused, match="secret 'PARTNER_SFTP_SECRET' is not set"):
        await gateway(password=None).list(pinned, "/in")
    with pytest.raises(SftpRefused, match="cannot be read"):
        await gateway().list(replace(pinned, host_key="ssh-ed25519 not-a-key"), "/in")
    assert await gateway().list(pinned, "/in") == []                           # admission: all four given


async def test_the_host_key_is_read_without_logging_in_and_another_key_is_refused(server):
    key = await gateway(password=None).host_key(replace(server["pinned"], host_key=None))
    assert key.line == server["pinned"].host_key and key.fingerprint == server["key"].get_fingerprint("sha256")
    other = asyncssh.generate_private_key("ssh-ed25519").export_public_key("openssh").decode().strip()
    with pytest.raises(SftpHostKeyMismatch, match="other than the pinned"):
        await gateway().list(replace(server["pinned"], host_key=other), "/in")


async def test_a_refused_login_is_its_own_error_and_every_failure_reads_as_words(server):
    with pytest.raises(SftpAuthFailed) as e:
        await gateway(password="wrong").list(server["pinned"], "/in")
    assert readable(e.value).startswith("The server refused the login")
    assert readable(SftpRefused("host 'x' is not in PARTNER_SFTP_ALLOWED_HOSTS")) == "host 'x' is not in PARTNER_SFTP_ALLOWED_HOSTS"
    assert readable(TimeoutError()) == "The server did not answer in time."
    assert readable(ConnectionRefusedError()) == "The server refused the connection on that port."
    assert readable(RuntimeError("raw server text")) == "The connection failed (RuntimeError)."  # never the raw text


# ── the real round trip ────────────────────────────────────────────────────
async def test_put_list_get_move_delete_and_the_check_against_a_real_sftp_server(server):
    gw, conn, root = gateway(), server["pinned"], server["root"]
    await gw.put(conn, "/out", "850_1.edi", b"ISA*00*")
    assert (root / "out" / "850_1.edi").read_bytes() == b"ISA*00*"
    (root / "in" / "b.txt").write_bytes(b"bb")
    (root / "in" / "a.txt").write_bytes(b"a")
    os.utime(root / "in" / "a.txt", (1_700_000_000, 1_700_000_000))           # older: listed first
    (root / "in" / "sub").mkdir()                                              # a folder is not a file
    listed = await gw.list(conn, "/in")
    assert [(f.name, f.size, f.path) for f in listed] == [("a.txt", 1, "/in/a.txt"), ("b.txt", 2, "/in/b.txt")]
    assert listed[0].modified_at is not None and listed[0].modified_at.timestamp() == 1_700_000_000
    assert await gw.get(conn, "/in/b.txt") == b"bb"
    await gw.move(conn, "/in/a.txt", "/processed/a.txt")
    assert (root / "processed" / "a.txt").exists() and not (root / "in" / "a.txt").exists()
    await gw.delete(conn, "/in/b.txt")
    assert not (root / "in" / "b.txt").exists()
    checks = await gw.check(conn, ["/in", "/processed", "/nowhere"])
    assert [(c.folder, c.ok, c.files, c.error) for c in checks] == [
        ("/in", True, 1, None), ("/processed", True, 1, None), ("/nowhere", False, None, "Folder not found.")]


# ── the guard's write rules ────────────────────────────────────────────────
class Settings:
    def __init__(self, write_hosts):
        self.partner_write_hosts = frozenset(write_hosts)


def test_a_write_needs_the_write_tick_the_right_folder_and_a_write_host():
    allow = writes_allowed(Settings({"127.0.0.1"}), attr="partner_write_hosts", name="PARTNER_SFTP_WRITE_HOSTS")
    on = Conn(can_write=True)
    assert allow("put", (Conn(), "/out", "f", b"x"), {}) == "writing is off for this connection"
    assert allow("put", (on, "/in", "f", b"x"), {}) == "a put outside the write folder"
    assert allow("move", (on, "/in/f", "/elsewhere/f"), {}) == "a move outside the read folder and its archive / error folders"
    assert allow("move", (on, "/out/f", "/processed/f"), {}) == "a move outside the read folder and its archive / error folders"
    assert allow("delete", (on, "/processed/f"), {}) == "a delete outside the read folder"
    assert allow("put", (replace(on, host="sftp.example.com"), "/out", "f", b"x"), {}) == "host not in PARTNER_SFTP_WRITE_HOSTS"
    assert writes_allowed(Settings(set()), attr="partner_write_hosts")("put", (on, "/out", "f", b"x"), {}) \
        == "host not in SFTP_WRITE_HOSTS"                                      # empty: no write anywhere
    for method, args in (("put", (on, "/out", "f", b"x")), ("move", (on, "/in/f", "/processed/f")),
                         ("move", (on, "/in/f", "/error/f")), ("delete", (on, "/in/f"))):
        assert allow(method, args, {}) is None, method                        # admissions


def test_a_send_with_writing_off_is_suppressed_never_a_failure():
    with pytest.raises(Suppressed) as e:
        write_folder(Conn())
    assert (e.value.refused.gateway, e.value.refused.method) == ("sftp", "put")
    assert e.value.refused.reason == "writing is off for connection partner: nothing was sent"
    assert write_folder(Conn(can_write=True)) == "/out"
    with pytest.raises(RuntimeError, match="no write folder"):
        write_folder(Conn(can_write=True, outbound_folder=""))


def test_the_would_have_written_summary_holds_no_bytes_and_no_plain_digest():
    data = b"ISA*00*the order itself"
    out = summary("put", (Conn(can_write=True), "/out", "850.edi", data), {})
    assert out["size"] == len(data) and out["folder"] == "/out" and out["name"] == "850.edi"
    assert "data" not in out and data.decode() not in repr(out)
    assert hashlib.sha256(data).hexdigest() not in repr(out)                   # a known file cannot be matched to it
    assert out["hmac"] == summary("put", (Conn(), "/out", "x", data), {})["hmac"]  # the same file, the same digest (one run)
    assert summary("move", (Conn(), "/in/a", "/processed/a"), {}) == {"connection": 1, "can_write": False,
                                                                       "src": "/in/a", "dst": "/processed/a"}


# ── configuration and the fake ─────────────────────────────────────────────
async def test_the_module_configures_it_from_its_environment_and_the_secret_is_read_at_call_time(server):
    env = {"PARTNER_SFTP_ALLOWED_HOSTS": " 127.0.0.1 , Sftp.Example.com,", "PARTNER_SFTP_SECRET": "wrong"}
    assert hosts(env, "PARTNER_SFTP_ALLOWED_HOSTS") == {"127.0.0.1", "sftp.example.com"}
    assert hosts({}, "PARTNER_SFTP_ALLOWED_HOSTS") == frozenset()
    gw = sftp_from_env(env, "PARTNER", connect_timeout=5)
    with pytest.raises(SftpAuthFailed):
        await gw.list(server["pinned"], "/in")
    env["PARTNER_SFTP_SECRET"] = PASSWORD                                       # changed after start: used at once
    assert await gw.list(server["pinned"], "/in") == []
    with pytest.raises(SftpRefused, match="not in PARTNER_SFTP_ALLOWED_HOSTS"):
        await sftp_from_env({}, "PARTNER").list(server["pinned"], "/in")


async def test_the_fake_records_each_call_and_can_be_told_to_fail():
    fake = FakeSftp({"/in/a.txt": b"a", "/in/deep/b.txt": b"b"})
    assert [f.name for f in await fake.list(None, "/in")] == ["a.txt"]          # this folder only
    await fake.put(None, "/out", "c.txt", b"ccc")
    await fake.move(None, "/in/a.txt", "/processed/a.txt")
    assert set(fake.files) == {"/in/deep/b.txt", "/out/c.txt", "/processed/a.txt"}
    assert [c[0] for c in fake.calls] == ["list", "put", "move"] and fake.calls[1] == ("put", ("/out", "c.txt", 3))
    fake.fail["get"] = SftpAuthFailed("refused")
    with pytest.raises(SftpAuthFailed):
        await fake.get(None, "/out/c.txt")
