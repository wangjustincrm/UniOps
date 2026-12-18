"""The provider's signing keys and their rotation (docs/design/identity-provider.md §8).

Two ways to run:
- **One key** (`ProviderSettings.key_encryption_key` unset): `ProviderSettings.key` signs and is the only key
  published, as before slice 5. Nothing rotates.
- **A key ring** (the key-encryption key set): the keys live in `identity_provider_keys`, the private part encrypted
  with AES-256-GCM (the kid as associated data) and emptied once the key is dropped. Every process reads the ring
  again at most every KEY_CACHE_SECONDS and then, under one advisory lock, keeps it in order:
  - no key yet: the first one (`ProviderSettings.key` when given, so tokens it signed stay good; else a new one);
  - the current key signed for KEY_ROTATE_DAYS less KEY_PUBLISH_AHEAD_SECONDS, and no next key yet: a new key,
    published now, that signs from KEY_PUBLISH_AHEAD_SECONDS on (never sooner than the end of the current key's
    days), so every client can read it before it meets a token it signed;
  - a key whose successor has signed for KEY_KEEP_SECONDS: dropped (unpublished, its private part emptied). By then
    every token it signed has expired: ID and logout tokens live minutes, and a module keeps an ID token as its
    sign-out hint at most a session (KEY_KEEP_SECONDS is at least SESSION_ABSOLUTE_SECONDS).
  The current key is the newest one whose `signs_from` has come; a hint (/end_session) is checked against every
  published key; `/jwks` serves every published key. An administrator can make the next key at once ("Rotate now",
  admin.py): it still waits KEY_PUBLISH_AHEAD_SECONDS before it signs.
Never logged or printed: a private key, the key-encryption key. Each new key and each drop is a security event.
"""
from __future__ import annotations

import asyncio
import base64
import os
import stat
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import TYPE_CHECKING, Any

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from joserfc.jwk import KeySet, RSAKey
from sqlalchemy import text

from uniops_base.identity.provider.crypto import SigningKey, SigningKeyError
from uniops_base.identity.sign_in import _event

if TYPE_CHECKING:
    from uniops_base.identity.provider.endpoints import IdentityProvider

_LOCK = text("SELECT pg_advisory_xact_lock(hashtext('identity_provider_keys'))")
_ALL = text("""SELECT kid, public_jwk, private_enc, signs_from, created_at, kind, dropped_at
FROM identity_provider_keys ORDER BY signs_from, id""")
_INSERT = text("""INSERT INTO identity_provider_keys (kid, public_jwk, private_enc, signs_from, kind, reason,
    created_at, created_by, created_by_name)
VALUES (:kid, CAST(:public AS jsonb), :private, :signs_from, :kind, :reason, :now, :by, :by_name)""")
_DROP = text("""UPDATE identity_provider_keys SET private_enc = NULL, dropped_at = :now
WHERE kid = :kid AND dropped_at IS NULL""")


def load_key_encryption_key(path: str) -> bytes:
    """32 bytes, base64 (url-safe or not) in a file only its owner can read (mode 600)."""
    if os.stat(path).st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        raise SigningKeyError(f"the key-encryption key file {path} must be readable by its owner only (chmod 600)")
    with open(path, "rb") as f:
        raw = f.read().strip()
    try:
        key = base64.urlsafe_b64decode(raw.replace(b"+", b"-").replace(b"/", b"_") + b"=" * (-len(raw) % 4))
    except ValueError:
        key = b""
    if len(key) != 32:
        raise SigningKeyError("the key-encryption key must be 32 bytes, in base64")  # never the value
    return key


def _seal(kek: bytes, kid: str, pem: bytes) -> bytes:
    nonce = os.urandom(12)
    return nonce + AESGCM(kek).encrypt(nonce, pem, kid.encode())


def _open(kek: bytes, kid: str, sealed: bytes) -> SigningKey:
    try:
        pem = AESGCM(kek).decrypt(sealed[:12], sealed[12:], kid.encode())
    except Exception:  # noqa: BLE001 — a wrong key-encryption key, or a changed row: never the bytes
        raise SigningKeyError(f"the signing key {kid} cannot be opened with this key-encryption key") from None
    key = SigningKey.from_pem(pem)
    if key.kid != kid:
        raise SigningKeyError(f"the signing key {kid} is not the key its row names")
    return key


def _new_pem() -> bytes:
    return RSAKey.generate_key(2048, private=True).as_pem(private=True)


@dataclass(frozen=True)
class RingKey:
    kid: str
    public: dict
    signs_from: datetime
    created_at: datetime
    kind: str
    key: SigningKey | None  # the private part; None once dropped
    dropped_at: datetime | None


@dataclass(frozen=True)
class KeyState:
    """A key as the read-only screen shows it (never its private part)."""
    kid: str
    state: str  # next | current | previous | dropped
    created_at: datetime
    signs_from: datetime
    signs_until: datetime | None
    published_until: datetime | None
    kind: str


class KeyRing:
    def __init__(self, provider: IdentityProvider) -> None:
        self.p = provider
        self._keys: list[RingKey] = []
        self._read_at: datetime | None = None
        self._lock = asyncio.Lock()

    @property
    def rotating(self) -> bool:
        return self.p.settings.key_encryption_key is not None

    # reading ───────────────────────────────────────────────────────────────────────────────────────────────────
    async def fresh(self, now: datetime) -> None:
        """The ring as the database has it, read again (and kept in order) at most every KEY_CACHE_SECONDS."""
        def recent() -> bool:
            return self._read_at is not None and timedelta(0) <= now - self._read_at < self.p.settings.limits.key_cache
        if not self.rotating or recent():
            return
        async with self._lock:
            if recent():
                return
            await self.keep_in_order(now)
            self._read_at = now

    async def keep_in_order(self, now: datetime, *, rotate_now: dict[str, Any] | None = None) -> RingKey | None:
        """Under the advisory lock: the first key, the next one when due (or `rotate_now`: {by, by_name, reason}),
        the drops; then the ring is read. Returns the key made by `rotate_now`."""
        lim, kek = self.p.settings.limits, self.p.settings.key_encryption_key
        assert kek is not None
        made: list[tuple[str, datetime, str]] = []
        dropped: list[str] = []
        new_key: RingKey | None = None
        async with self.p.app.engine.begin() as c:
            await c.execute(_LOCK)
            rows = (await c.execute(_ALL)).all()
            live = [r for r in rows if r.dropped_at is None]

            async def add(signs_from: datetime, kind: str, pem: bytes | None = None, **who: Any) -> str:
                pem = pem or await asyncio.to_thread(_new_pem)
                key = SigningKey.from_pem(pem)
                await c.execute(_INSERT, {"kid": key.kid, "public": _json(key.public_jwks()["keys"][0]),
                                          "private": _seal(kek, key.kid, pem), "signs_from": signs_from,
                                          "kind": kind, "reason": who.get("reason"), "now": now,
                                          "by": who.get("by"), "by_name": who.get("by_name") or "SYSTEM"})
                made.append((key.kid, signs_from, kind))
                return key.kid

            if not live:
                first = self.p.settings.key
                pem = first.private.as_pem(private=True) if first is not None else None
                if first is None or first.kid not in {r.kid for r in rows}:  # a dropped key never comes back
                    await add(now, "first", pem)
            else:
                signing = [r for r in live if r.signs_from <= now]
                current = signing[-1] if signing else live[0]
                waiting = [r for r in live if r.signs_from > now]
                if rotate_now is not None:
                    if waiting:
                        raise KeyPending(waiting[0].kid, waiting[0].signs_from)
                    await add(now + lim.key_publish_ahead, "administrator", **rotate_now)
                elif not waiting and now >= current.signs_from + timedelta(days=lim.key_rotate_days) \
                        - lim.key_publish_ahead:
                    await add(max(now + lim.key_publish_ahead,
                                  current.signs_from + timedelta(days=lim.key_rotate_days)), "schedule")
                for older, newer in zip(live, live[1:]):
                    if newer.signs_from + lim.key_keep <= now:
                        await c.execute(_DROP, {"kid": older.kid, "now": now})
                        dropped.append(older.kid)
            rows = (await c.execute(_ALL)).all()
        self._keys = [RingKey(r.kid, r.public_jwk, r.signs_from, r.created_at, r.kind,
                              _open(kek, r.kid, r.private_enc) if r.private_enc is not None else None, r.dropped_at)
                      for r in rows]
        for kid, signs_from, kind in made:
            if kind == "administrator":  # its event is the administrator's, with the reason (admin.py)
                new_key = next(k for k in self._keys if k.kid == kid)
            else:
                await _event("idp_key_created", kid=kid, until=signs_from.isoformat(), reason=kind)
        for kid in dropped:
            await _event("idp_key_dropped", kid=kid)
        return new_key

    def _live(self) -> list[RingKey]:
        return [k for k in self._keys if k.dropped_at is None and k.key is not None]

    def current(self, now: datetime) -> SigningKey:
        """The key that signs now."""
        if not self.rotating:
            assert self.p.settings.key is not None
            return self.p.settings.key
        live = self._live()
        signing = [k for k in live if k.signs_from <= now]
        if not signing:
            raise RuntimeError("the provider has no signing key yet (the ring is read at the first request)")
        return signing[-1].key  # type: ignore[return-value]

    def published(self, now: datetime) -> list[dict]:
        """The public JWKs served at /jwks: the next key, the current, and each older one until its keep has passed
        (even before a process drops it)."""
        if not self.rotating:
            assert self.p.settings.key is not None
            return self.p.settings.key.public_jwks()["keys"]
        live = self._live()
        keep = self.p.settings.limits.key_keep
        return [k.public for i, k in enumerate(live)
                if i + 1 >= len(live) or live[i + 1].signs_from + keep > now]

    def keyset(self, now: datetime) -> KeySet:
        return KeySet.import_key_set({"keys": self.published(now)})

    def states(self, now: datetime) -> list[KeyState]:
        """Every key, newest first, as the screen shows it."""
        keep = self.p.settings.limits.key_keep
        out: list[KeyState] = []
        rows = self._keys
        current = max((k.signs_from for k in rows if k.dropped_at is None and k.signs_from <= now), default=None)
        for i, k in enumerate(rows):
            nxt = rows[i + 1].signs_from if i + 1 < len(rows) else None
            state = ("dropped" if k.dropped_at is not None else "next" if k.signs_from > now
                     else "current" if k.signs_from == current else "previous")
            out.append(KeyState(k.kid, state, k.created_at, k.signs_from, nxt,
                                k.dropped_at or (nxt + keep if nxt is not None else None), k.kind))
        return out[::-1]


class KeyPending(Exception):
    def __init__(self, kid: str, signs_from: datetime) -> None:
        super().__init__(kid)
        self.kid, self.signs_from = kid, signs_from


def _json(d: dict) -> str:
    import json
    return json.dumps(d, sort_keys=True)


__all__ = ["KeyPending", "KeyRing", "KeyState", "load_key_encryption_key"]
