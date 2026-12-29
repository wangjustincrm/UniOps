"""Every number of the provider's sign-in (note §5.2, §5.3, §8): one settings object, today's values as defaults.

The hosting application reads it from its environment (`ProviderLimits.from_env(env, prefix)`, the names below after
the prefix) and hands it to `ProviderSettings(limits=)`; a value out of its bounds, or two that do not fit together,
refuse to start with a plain message naming the variable. `as_log()` is what the start-up row of the security log
records.

| name (after the prefix)      | default | bounds         | what                                                  |
|------------------------------|---------|----------------|-------------------------------------------------------|
| LOCK_FAILURES                | 30      | 3 – 100        | failures within the window that lock an account, from |
|                              |         |                | any addresses (password guessing stays limited)       |
| LOCK_PAIR_FAILURES           | 5       | 3 – 100        | the same, for one account from one address: locks it  |
|                              |         |                | there only (#5, the strict one; at or above           |
|                              |         |                | LOCK_FAILURES it adds nothing: the account locks too) |
| LOCK_ADDRESS_FAILURES        | 300     | 3 – 10000      | from one address, any accounts: a flood guard, high   |
|                              |         |                | so one office behind one NAT is not locked out        |
|                              |         |                | (>= LOCK_FAILURES)                                    |
| LOCK_ADDRESS_ACCOUNTS        | 10      | 3 – 100        | an address whose failures touch more accounts than    |
|                              |         |                | this is locked: a spray guard (an office mistypes its |
|                              |         |                | own few accounts; a sprayer tries many)               |
| LOCK_WINDOW_SECONDS          | 900     | 60 – 86400     | the window the failures are counted in                |
| LOCK_SECONDS                 | 900     | 60 – 86400     | how long a lock lasts (then it unlocks by itself)     |
| SESSION_IDLE_SECONDS         | 7200    | 300 – 86400    | the provider session ends after this long unused      |
| SESSION_ABSOLUTE_SECONDS     | 43200   | 300 – 604800   | and after this long in any case (>= the idle time)    |
| CODE_LENGTH                  | 6       | 6 – 10         | digits of the e-mailed code                           |
| CODE_SECONDS                 | 600     | 60 – 3600      | how long a code works                                 |
| CODE_TRIES                   | 4       | 1 – 10         | wrong tries one code allows (below LOCK_PAIR_FAILURES,|
|                              |         |                | so "ask for a new code" comes before the pair lock)   |
| CODE_RESEND_SECONDS          | 60      | 10 – 600       | the wait before another code (< CODE_SECONDS)         |
| CODE_RESENDS_PER_HOUR        | 5       | 1 – 20         | codes one person can be sent in an hour               |
| LOGOUT_TRIES                 | 10      | 1 – 100        | tries to send a module its back-channel logout (§7)   |
| LOGOUT_RETRY_SECONDS         | 30      | 5 – 3600       | the wait between two tries                            |
| LOGOUT_TIMEOUT_SECONDS       | 5       | 1 – 60         | how long one try waits for the module's answer        |
| PASSWORD_MIN_LENGTH          | 8       | 8 – 64         | characters a new password needs (as today)            |
| PASSWORD_EXPIRY_DAYS         | 0       | 0 – 3650       | a password older than this must be changed (0: never) |
| PASSWORD_CHANGE_SECONDS      | 600     | 60 – 3600      | how long the "choose a new password" page works       |
| PASSWORD_LINK_SECONDS        | 1800    | 300 – 86400    | how long a "set your password" link works (once)      |
| FORGOT_LINKS_PER_HOUR        | 3       | 1 – 20         | "Forgot password" links one person gets in an hour    |
| KEY_ROTATE_DAYS              | 90      | 7 – 365        | how long a signing key signs before the next one      |
| KEY_PUBLISH_AHEAD_SECONDS    | 86400   | 300 – 2592000  | the next key is published this long before it signs   |
| KEY_KEEP_SECONDS             | 172800  | 3600 – 2592000 | an old key stays published this long after it stopped |
| KEY_CACHE_SECONDS            | 60      | 5 – 600        | how often a process reads the keys again              |
"""
from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass, fields
from datetime import timedelta
from typing import Any

# field → (environment name after the prefix, lower bound, upper bound); times in seconds
_SPEC: dict[str, tuple[str, int, int]] = {
    "account_limit": ("LOCK_FAILURES", 3, 100),
    "pair_limit": ("LOCK_PAIR_FAILURES", 3, 100),
    "address_accounts": ("LOCK_ADDRESS_ACCOUNTS", 3, 100),
    "address_limit": ("LOCK_ADDRESS_FAILURES", 3, 10000),
    "window": ("LOCK_WINDOW_SECONDS", 60, 86400),  # at most a day: failures older than a day are removed
    "lock_for": ("LOCK_SECONDS", 60, 86400),
    "session_idle": ("SESSION_IDLE_SECONDS", 300, 86400),
    "session_absolute": ("SESSION_ABSOLUTE_SECONDS", 300, 604800),
    "code_length": ("CODE_LENGTH", 6, 10),
    "code_ttl": ("CODE_SECONDS", 60, 3600),
    "code_tries": ("CODE_TRIES", 1, 10),
    "code_resend_wait": ("CODE_RESEND_SECONDS", 10, 600),
    "code_resends_per_hour": ("CODE_RESENDS_PER_HOUR", 1, 20),
    "logout_tries": ("LOGOUT_TRIES", 1, 100),
    "logout_retry": ("LOGOUT_RETRY_SECONDS", 5, 3600),
    "logout_timeout": ("LOGOUT_TIMEOUT_SECONDS", 1, 60),
    "password_min_length": ("PASSWORD_MIN_LENGTH", 8, 64),
    "password_expiry_days": ("PASSWORD_EXPIRY_DAYS", 0, 3650),
    "password_change_ttl": ("PASSWORD_CHANGE_SECONDS", 60, 3600),
    "password_link_ttl": ("PASSWORD_LINK_SECONDS", 300, 86400),
    "forgot_links_per_hour": ("FORGOT_LINKS_PER_HOUR", 1, 20),
    "key_rotate_days": ("KEY_ROTATE_DAYS", 7, 365),
    "key_publish_ahead": ("KEY_PUBLISH_AHEAD_SECONDS", 300, 2592000),
    "key_keep": ("KEY_KEEP_SECONDS", 3600, 2592000),
    "key_cache": ("KEY_CACHE_SECONDS", 5, 600),
}
_NAMES = re.compile(r"\b(" + "|".join(sorted((s[0] for s in _SPEC.values()), key=len, reverse=True)) + r")\b")


def lock_keys(account: str, ip: str | None) -> list[str]:
    """#5: what an attempt counts toward: the account from anywhere (`user:<id>`, or `name:<hash>` for a name nobody
    has), that account from this address (`<account>@<address>`, the strict one: it locks the account there only),
    and the address alone (`ip:<address>`: a flood guard set high, as one office behind one NAT is many people, and a
    spray guard: locked once its failures touch more than LOCK_ADDRESS_ACCOUNTS accounts)."""
    return [account, *([f"{account}@{ip}", f"ip:{ip}"] if ip else [])]


def locked_what(locked: set[str]) -> str:
    """For an event: "address" when only the address-wide guard refuses, else "account"."""
    return "address" if all(k.startswith("ip:") for k in locked) else "account"


@dataclass(frozen=True)
class ProviderLimits:
    account_limit: int = 30  # user 2026-12-29: a stranger cannot keep one person out with 10 tries
    pair_limit: int = 5
    address_accounts: int = 10
    address_limit: int = 300
    window: timedelta = timedelta(minutes=15)
    lock_for: timedelta = timedelta(minutes=15)
    session_idle: timedelta = timedelta(hours=2)
    session_absolute: timedelta = timedelta(hours=12)
    code_length: int = 6
    code_ttl: timedelta = timedelta(minutes=10)
    code_tries: int = 4  # 2026-12-29: one under the pair lock (5), so a new code is reachable first
    code_resend_wait: timedelta = timedelta(seconds=60)
    code_resends_per_hour: int = 5
    logout_tries: int = 10
    logout_retry: timedelta = timedelta(seconds=30)
    logout_timeout: timedelta = timedelta(seconds=5)
    password_min_length: int = 8
    password_expiry_days: int = 0
    password_change_ttl: timedelta = timedelta(minutes=10)
    password_link_ttl: timedelta = timedelta(minutes=30)
    forgot_links_per_hour: int = 3
    key_rotate_days: int = 90
    key_publish_ahead: timedelta = timedelta(days=1)
    key_keep: timedelta = timedelta(days=2)
    key_cache: timedelta = timedelta(seconds=60)

    def __post_init__(self) -> None:
        problems = [f"{_SPEC[k][0]} must be a whole number from {lo} to {hi}{' (seconds)' if self._time(k) else ''}"
                    for k, (_, lo, hi) in _SPEC.items() if not lo <= self._number(k) <= hi]
        if self.address_limit < self.account_limit:
            problems.append("LOCK_ADDRESS_FAILURES must be at least LOCK_FAILURES")
        if self.session_absolute < self.session_idle:
            problems.append("SESSION_ABSOLUTE_SECONDS must be at least SESSION_IDLE_SECONDS")
        if self.code_resend_wait >= self.code_ttl:
            problems.append("CODE_RESEND_SECONDS must be shorter than CODE_SECONDS")
        if self.key_cache >= self.key_publish_ahead:  # every process must have read the next key before it signs
            problems.append("KEY_CACHE_SECONDS must be shorter than KEY_PUBLISH_AHEAD_SECONDS")
        if self.key_publish_ahead >= timedelta(days=self.key_rotate_days):
            problems.append("KEY_PUBLISH_AHEAD_SECONDS must be shorter than KEY_ROTATE_DAYS")
        if self.key_keep < self.session_absolute:  # a module keeps an ID token as its sign-out hint that long
            problems.append("KEY_KEEP_SECONDS must be at least SESSION_ABSOLUTE_SECONDS")
        if problems:
            raise ValueError("the provider's limits: " + "; ".join(problems))

    def _time(self, name: str) -> bool:
        return isinstance(getattr(self, name), timedelta)

    def _number(self, name: str) -> float:
        v = getattr(self, name)
        return v.total_seconds() if isinstance(v, timedelta) else v

    @classmethod
    def from_env(cls, env: Mapping[str, str], prefix: str) -> ProviderLimits:
        """The limits named `prefix + name` in `env`; a name not set (or empty) keeps its default."""
        values: dict[str, Any] = {}
        for f in fields(cls):
            name = prefix + _SPEC[f.name][0]
            raw = (env.get(name) or "").strip()
            if not raw:
                continue
            if not (raw.isascii() and raw.isdigit()):
                raise ValueError(f"the provider's limits: {name} must be a whole number, not {raw[:20]!r}")
            values[f.name] = timedelta(seconds=int(raw)) if isinstance(f.default, timedelta) else int(raw)
        try:
            return cls(**values)
        except ValueError as e:  # the full names, as they are set
            raise ValueError(_NAMES.sub(lambda m: prefix + m.group(0), str(e))) from None

    def as_log(self) -> dict[str, int]:
        """The effective values, by their environment name (without the prefix), times in seconds."""
        return {_SPEC[k][0]: int(self._number(k)) for k in _SPEC}


__all__ = ["ProviderLimits", "lock_keys", "locked_what"]
