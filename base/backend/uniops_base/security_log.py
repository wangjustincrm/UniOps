"""The security log (≈ ABP SecurityLog; phase 2 gap 10, ported from the first module's own, with no business names).
What the module decides about who may do what, as `SecurityEvent`s saved in a table of the module's own
(`SecurityLogRecordMixin`; the module names it, as the audit table):

- every refusal (a 403 from the gate: `authorization.on_denied`), with the person, the key, the route, the address
  and the request id;
- a data filter turned off by a person (`data_filter.disabled`), with the reason; a failure to write it stops the
  bypass (fail closed);
- identity's own events (`security.record`): signed in, a sign-in failed, signed out, sessions ended, Login-as started
  and ended, an account linked or unlinked; the logger line stays beside the row. Written as they happen, in their own
  transaction (an event whose request then rolls back stays recorded, as a refusal does);
- at start-up, what the server runs with: every feature's effective value, the switches the composition root names
  (values), and the NAMES of the secret variables that are set — never a value. Also one JSON line on the logger.

Each row is written in a session and transaction of its own: the refused request's unit of work rolls back, the row
stays. `SecurityLog(model).install(app)` registers the listeners; installing another app's log replaces them (one
process, one log), and with none installed a data filter's bypass is refused as before.
"""
from __future__ import annotations

import fnmatch
import json
import logging
import os
import uuid
from collections.abc import Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from sqlalchemy import DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from uniops_base import correlation
from uniops_base.authorization import off_denied, on_denied
from uniops_base.clock import clock
from uniops_base.data_filter import off_filter_disabled, on_filter_disabled
from uniops_base.request_log import current_route
from uniops_base import security
from uniops_base.security import SecurityEvent

if TYPE_CHECKING:
    from uniops_base.app import BaseApp

logger = logging.getLogger("uniops_base.security_log")
# names that hold a secret: only whether they are set is ever written
SECRET_PATTERNS = ("*SECRET*", "*PASS*", "*CREDENTIAL*", "*_TOKEN", "*_KEY")  # PASSWORD, PG_PASS, *_PASSWD, …
# Known public names a pattern matches though they hold no secret (GPG_KEY: the python image's release-signing key id),
# left out of the start-up row; an application may give its own list.
NOT_SECRETS = ("GPG_KEY",)


class SecurityLogRecordMixin:
    """One security event. Append-only in a module that installs the trigger (append_only), as the audit log."""
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, index=True)
    level: Mapped[str] = mapped_column(String(10), nullable=False)  # INFO | WARNING
    action: Mapped[str] = mapped_column(String(50), nullable=False, index=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)  # the line a person reads
    user_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    user_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    role: Mapped[str | None] = mapped_column(String(255), nullable=True)
    permission: Mapped[str | None] = mapped_column(String(200), nullable=True)
    route: Mapped[str | None] = mapped_column(String(500), nullable=True)
    correlation_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    client_ip: Mapped[str | None] = mapped_column(String(64), nullable=True)
    detail: Mapped[dict | None] = mapped_column(JSONB, nullable=True)


def describe(e: SecurityEvent) -> str:
    """The line a person reads."""
    who = f"{e.user_name or 'unknown'} ({e.role or 'no role'})"
    if e.detail.get("login_as_by"):
        who = f"{e.detail['login_as_by']} acting as {who}"
    if e.action == "data_filter_disabled":
        text = f"data filter off: {who} turned \"{e.detail.get('filter')}\" off — {e.detail.get('reason')}"
    elif e.action == "server_started":
        text = str(e.detail.get("summary", "server started"))
    elif e.action == "starting_set_applied":  # it can raise the actor's own role (permission-keys.md §4): said plainly
        d = e.detail
        text = (f"starting set applied: {d.get('role')}, {', '.join(d.get('keys') or [])} — by {e.user_name or 'someone'}"
                f": {d.get('reason') or 'no reason given'}")
    elif e.action == "break_glass_admin":  # the recorded way back (identity/break_glass.py): what it changed, and why
        d = e.detail
        text = (f"break-glass: {d.get('login')} given the {d.get('role')} role back "
                f"({'; '.join(d.get('changed') or [])}): {d.get('reason') or 'no reason given'}")
    elif e.action == "identity_moved":  # identity/move_from_uniops.py: what an apply changed, and why
        d = e.detail
        text = (f"identity moved from identity-api ({d.get('command')}): {d.get('create', 0)} added, "
                f"{d.get('update', 0)} changed, {d.get('skip', 0)} skipped — {d.get('reason') or 'no reason given'}")
    elif e.action == "transition_refused":
        d = e.detail
        text = (f"refused: {who} tried \"{d.get('label')}\" on {d.get('record_type')} {d.get('id')}, "
                "outside the records they may change")
    elif e.action == "record_file_refused":
        d = e.detail
        what = {"program": "a program", "markup": "a web page", "macros": "a file with macros"}.get(d.get("found"),
                                                                                                  "a file")
        text = f"refused: {who} tried to attach {what}, \"{d.get('name')}\", to {d.get('record_type')} {d.get('id')}"
    elif e.action == "record_print_refused":
        d = e.detail
        why = {"slots": "too many documents were being printed", "timeout": "it took too long"}.get(
            d.get("what"), f"it was too large ({d.get('what')})")
        text = f"refused: {who} tried to print {d.get('record_type')} {d.get('id')}: {why}"
    elif e.action in ACCESS_WORDS:  # #14: who changed whose access, and how (never "refused": it was done)
        d = e.detail
        by = e.user_name or "someone"
        if d.get("login_as_by"):
            by = f"{d['login_as_by']} acting as {by}"
        reason = d.get("reason")
        text = ACCESS_WORDS[e.action](by, d) + (f" (reason: {REASONS.get(reason, reason)})" if reason else "")
    elif e.action in WORDS:
        d = e.detail
        by_admin = d.get("target_name") and d.get("target_user_id")  # done to someone else
        words = WORDS_BY.get(e.action, WORDS[e.action]) if by_admin else WORDS[e.action]
        reason, cause = d.get("reason"), d.get("cause")
        text = words.format(who=e.user_name or "someone", reason=REASONS.get(reason, reason) or "no reason given",
                            target=d.get("target_name") or "someone", cause=REASONS.get(cause, cause) or "",
                            issuer=d.get("issuer") or "", sessions=d.get("sessions", ""),
                            until=_when(d.get("until")), ip=e.client_ip or "an unknown address",
                            client=d.get("client_id") or "a module", tries=d.get("tries", ""))
    else:
        text = f"refused: {who} " + (f"needs {e.permission}" if e.permission else e.action.replace("_", " "))
    return text + (f" on {e.route}" if e.route else "")


# identity's own events (saved through security.record), in words
WORDS = {
    "login_succeeded": "{who} signed in",
    "login_failed": "a sign-in failed: {reason}",
    "idp_sign_in_succeeded": "{who} signed in to the identity provider",
    "idp_sign_in_failed": "{who} could not sign in to the identity provider: {reason}",
    "idp_client_refused": "the identity provider refused a client: {reason}",
    "idp_account_locked": "{who}: sign-in locked after too many failures, until {until}",
    "idp_address_locked": "sign-in from {ip} locked after too many failures, until {until}",
    "idp_account_address_locked": "{who}: sign-in from {ip} locked after too many failures, until {until}",
    "idp_address_locked_spray": "sign-in from {ip} locked: failures on too many accounts, until {until}",
    "idp_account_unlocked": "{who}'s sign-in was unlocked ({reason})",
    "idp_code_sent": "a sign-in code was sent to {who}",
    "idp_code_resend_refused": "{who} was refused another sign-in code: {reason}",
    "idp_session_ended": "{who}'s identity provider session ended: {cause}",
    "idp_backchannel_failed": "the identity provider could not tell {client} that {who}'s session ended ({cause}), "
                              "after {tries} tries: {reason}",
    "idp_password_expired": "{who}'s password expired: a new one is asked for at sign-in",
    "idp_password_changed": "{who} chose a new password",
    "idp_password_change_refused": "{who} could not change their password: {reason}",
    "idp_reset_link_sent": "{who} was sent a link to set their password ({reason})",
    "idp_reset_completed": "{who} set a new password with a one-time link",
    "idp_reset_link_refused": "no password link was sent for {who}: {reason}",
    "idp_key_created": "a new signing key was published ({reason}); it signs from {until}",
    "idp_key_dropped": "an old signing key was dropped: every token it signed has expired",
    "idp_key_rotated": "{who} rotated the signing key ({reason}); the new key signs from {until}",
    "logout": "{who} signed out",
    "sessions_revoked": "{who}: {sessions} session(s) ended ({reason})",
    "impersonation_started": "{who} logged in as {target}: {reason}",
    "impersonation_ended": "{who}'s Login-as as {target} ended ({cause})",
    "user_email_changed": "{who} changed their e-mail address",
    "sign_in_account_linked": "{who} linked an account at {issuer} to {target}",
    "sign_in_account_unlinked": "{who} unlinked an account at {issuer} from {target}",
    "backchannel_logout_refused": "a sign-out message said to come from the identity provider was refused: {reason}",
}


def _keys(d: Mapping[str, Any]) -> str:
    """What a change of keys did: "added a, b; removed c"."""
    parts = [f"{how} {', '.join(d.get(how) or [])}" for how in ("added", "removed") if d.get(how)]
    return "; ".join(parts) or "changed nothing"


def _role(d: Mapping[str, Any]) -> str:
    """A role in a sentence: its label (an older event has only its key)."""
    return d.get("role_label") or d.get("role_key") or "unknown"


def _owner(d: Mapping[str, Any]) -> str:
    """Whose data or field access it is: a role (its label) or a unit (its code)."""
    return f"the role {_role(d)}" if d.get("role_key") else f"the unit {d.get('org_unit') or 'unknown'}"


def _zone(z: Any) -> str:
    return z or "anywhere"


# who is asked for the e-mailed sign-in code (identity/provider/sign_in_code.py), in words
_ASKED = {"off": "nobody", "per_user": "the people chosen", "everyone": "everyone"}


# #14: a change of who may do what, done by `by` (the event's person) to `target` (a person), a role or a unit. The
# sentence names a role by its label (the key stays in the details) and a unit by its code.
ACCESS_WORDS: dict[str, Callable[[str, Mapping[str, Any]], str]] = {
    "user_role_granted": lambda by, d: f"{by} gave {d.get('target_name') or 'someone'} the role {_role(d)}",
    "user_role_revoked": lambda by, d: f"{by} took the role {_role(d)} from {d.get('target_name') or 'someone'}",
    "user_permissions_changed": lambda by, d: f"{by} changed {d.get('target_name') or 'someone'}'s own keys: {_keys(d)}",
    "role_permissions_changed": lambda by, d: f"{by} changed the keys of the role {_role(d)}: {_keys(d)}",
    "org_unit_role_added": lambda by, d: f"{by} gave the unit {d.get('org_unit')} the role {_role(d)}",
    "org_unit_role_removed": lambda by, d: f"{by} took the role {_role(d)} from the unit {d.get('org_unit')}",
    "org_unit_member_added": lambda by, d: f"{by} added {d.get('target_name') or 'someone'} to the unit {d.get('org_unit')}",
    "org_unit_member_removed": lambda by, d: (f"{by} removed {d.get('target_name') or 'someone'} from the unit "
                                              f"{d.get('org_unit')}"),
    "user_deactivated": lambda by, d: f"{by} deactivated {d.get('target_name') or 'someone'}",
    "user_reactivated": lambda by, d: f"{by} reactivated {d.get('target_name') or 'someone'}",
    "role_retired": lambda by, d: f"{by} retired the role {_role(d)}",
    "role_default_changed": lambda by, d: (
        f"{by} made the role {_role(d)} a default role: every new person gets it" if d.get("is_default")
        else f"{by} turned off Default on the role {_role(d)}: new people no longer get it"),
    "role_zone_changed": lambda by, d: (f"{by} changed the role {_role(d)}'s network zone from "
                                        f"{_zone(d.get('zone_from'))} to {_zone(d.get('zone_to'))}"),
    "user_sign_in_code_changed": lambda by, d: (f"{by} turned the sign-in code {'on' if d.get('ask') else 'off'} for "
                                                + ("themselves" if d.get("target_name") == by
                                                   else d.get("target_name") or "someone")),
    "sign_in_code_mode_changed": lambda by, d: (f"{by} changed who is asked for a sign-in code from "
                                                f"{_ASKED.get(d.get('mode_from'), d.get('mode_from'))} to "
                                                f"{_ASKED.get(d.get('mode_to'), d.get('mode_to'))}"),
    "data_access_changed": lambda by, d: (f"{by} set {_owner(d)}'s data access to {d.get('record_type')} "
                                          f"({d.get('rule_action')}) to {d.get('mode')}"),
    "field_access_changed": lambda by, d: (f"{by} changed {_owner(d)}'s access to the field {d.get('record_type')}."
                                           f"{d.get('field')} from {d.get('level_from')} to {d.get('level_to')}"),
}
# The identity provider's reason codes (docs/design/identity-provider.md §9) in words; any other reason (a person's
# own words, a code not listed) is shown as it is
REASONS = {
    "wrong_password": "wrong password",
    "unknown_name": "no account has that sign-in name",
    "no_password": "the account has no password yet",
    "user_inactive": "the account is deactivated",
    "locked": "sign-in is locked after too many failures",
    "csrf": "the form did not come from this browser's sign-in page",
    "wrong_current_password": "the current password was wrong",
    "code_wrong": "wrong code",
    "code_expired": "the code had expired",
    "code_spent": "the code's tries were used up",
    "no_email": "there is no e-mail address for the code",
    "wait": "asked again before the wait was over",
    "hourly": "too many codes in the last hour",
    "no_basic_auth": "the client did not say who it is",
    "unknown_client": "no such client",
    "wrong_secret": "the client's secret is wrong",
    "code_reused": "an authorization code was used twice",
    "signed_out": "signed out",
    "provider_signed_out": "signed out at the identity provider",
    "everywhere": "signed out everywhere by an administrator",
    "deactivated": "the account was deactivated",
    "password_changed": "the password was changed",
    "first": "the provider's first key",
    "schedule": "on schedule",
    "forgot": "asked for with \"Forgot password?\" on the sign-in page",
    "logout_token_missing": "it carried no logout token",
    "logout_token_malformed": "the logout token is not a token",
    "logout_token_algorithm": "the logout token's algorithm is not accepted",
    "logout_token_type": "the token is not a logout token",
    "logout_token_invalid": "the logout token's signature, issuer or audience is wrong",
    "logout_token_not_yet_valid": "the logout token is dated in the future",
    "logout_token_expired": "the logout token has expired",
    "logout_token_too_old": "the logout token was made too long ago",
    "logout_token_jti": "the logout token has no usable id (jti)",
    "logout_token_replayed": "the same logout token was sent again",
    "logout_token_event": "the token does not say it is a logout",
    "logout_token_nonce": "the logout token carries a nonce",
    "logout_token_names_nobody": "the logout token names no session and no person",
    "token_key_unknown": "the token was signed with a key the provider does not publish",
    # OAuth's own error codes, from the authorization request
    "invalid_request": "the sign-in request was malformed",
    "unauthorized_client": "the client may not ask for this",
    "unsupported_response_type": "the client asked for an answer this provider does not give",
    "invalid_scope": "the client asked for an unknown scope",
}


def _when(iso: str | None) -> str:
    """`until` as a person reads it: 2026-12-17 09:30 UTC."""
    if not iso:
        return ""
    try:
        return datetime.fromisoformat(iso).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")
    except ValueError:
        return iso


# Done by an administrator to someone else (the detail names them): the person is who did it (UX round 5)
WORDS_BY = {
    "sessions_revoked": "{who} ended {target}'s {sessions} session(s) ({reason})",
    "idp_account_unlocked": "{who} unlocked {target}'s sign-in ({reason})",
    "idp_reset_link_sent": "{who} sent {target} a link to set their password ({reason})",
    "user_email_changed": "{who} changed {target}'s e-mail address",
}


def secrets_set(environ: Mapping[str, str], patterns: Sequence[str] = SECRET_PATTERNS,
                not_secrets: Sequence[str] = NOT_SECRETS) -> list[str]:
    """The names (only) of the variables holding a secret that are set (a known public name left out)."""
    public = {n.upper() for n in not_secrets}
    return sorted(k for k, v in environ.items() if v and k.upper() not in public
                  and any(fnmatch.fnmatchcase(k.upper(), p) for p in patterns))


class SqlSecurityLogStore:
    """A `SecurityLogStore`: one row per event in the module's table, in a session of its own."""

    def __init__(self, model: type, session_factory: Any) -> None:
        self.model, self.session_factory = model, session_factory

    async def save(self, event: SecurityEvent, uow: Any = None, *, level: str = "WARNING") -> None:
        uid = uuid.UUID(event.user_id) if event.user_id else None
        async with self.session_factory() as s:
            s.add(self.model(at=clock().now(), level=level, action=event.action, text=describe(event), user_id=uid,
                             user_name=event.user_name, role=event.role, permission=event.permission,
                             route=event.route, correlation_id=event.correlation_id, client_ip=event.client_ip,
                             detail=event.detail or None))
            await s.commit()


def _ip(actor: Any) -> str | None:
    ip = getattr(getattr(actor, "network", None), "ip", None)
    return str(ip) if ip is not None else None  # an address object on the network


class SecurityLog:
    """What a composition root installs. `switches`: the module's own on/off values to record at start-up (never a
    secret); `secret_patterns`: which variable names hold secrets (their names are recorded when set); `not_secrets`:
    known public names those patterns match (NOT_SECRETS); `environ`: the environment the app was built from (default:
    the process's)."""
    _current: SecurityLog | None = None

    def __init__(self, model: type, *, switches: Callable[[], Mapping[str, Any]] | None = None,
                 secret_patterns: Sequence[str] = SECRET_PATTERNS, not_secrets: Sequence[str] = NOT_SECRETS,
                 environ: Mapping[str, str] | None = None) -> None:
        self.model, self.switches, self.secret_patterns = model, switches, tuple(secret_patterns)
        self.not_secrets = tuple(not_secrets)
        self.environ = environ
        self.store: SqlSecurityLogStore | None = None
        self.app: BaseApp | None = None

    async def _refused(self, uow: Any, key: str) -> None:
        a = uow.actor
        assert self.store is not None
        await self.store.save(SecurityEvent(
            action="permission_denied", user_id=str(a.user_id) if a.user_id else None, user_name=a.name, role=a.role,
            permission=key, route=current_route(), correlation_id=correlation.current(), client_ip=_ip(a),
            detail=security.login_as(a)))

    async def _identity_event(self, event: SecurityEvent, level: str) -> None:
        assert self.store is not None
        await self.store.save(event, level=level)

    async def _filter_off(self, actor: Any, name: str, reason: str) -> None:
        assert self.store is not None
        await self.store.save(SecurityEvent(
            action="data_filter_disabled", user_id=str(actor.user_id) if actor and actor.user_id else None,
            user_name=actor.name if actor else "no actor", role=actor.role if actor else None, route=current_route(),
            correlation_id=correlation.current(), client_ip=_ip(actor), 
            detail={"filter": name, "reason": reason, **security.login_as(actor)}))

    def install(self, app: BaseApp) -> SecurityLog:
        """This app's log hears every refusal and bypass from now on (the previous one's no longer does), and writes
        the start-up row when the app starts."""
        if SecurityLog._current is not None:
            SecurityLog._current.uninstall()
        self.app, self.store = app, SqlSecurityLogStore(self.model, app.session_factory)
        on_denied(self._refused)
        on_filter_disabled(self._filter_off)
        security.use_sink(self._identity_event)
        app.startup.append(self.log_startup)
        SecurityLog._current = self
        return self

    def uninstall(self) -> None:
        off_denied(self._refused)
        off_filter_disabled(self._filter_off)
        if security.current_sink() == self._identity_event:
            security.use_sink(None)
        if SecurityLog._current is self:
            SecurityLog._current = None

    def running_with(self, environ: Mapping[str, str] | None = None) -> dict[str, Any]:
        """What the server runs with: features (effective), the module's switches, the secrets' names."""
        assert self.app is not None
        env = environ if environ is not None else self.environ if self.environ is not None else os.environ
        return {"features": {f["name"]: bool(f["effective"]) for f in self.app.features.state()},
                "switches": dict(self.switches()) if self.switches else {},
                "secrets_set": secrets_set(env, self.secret_patterns, self.not_secrets)}

    async def log_startup(self, environ: Mapping[str, str] | None = None) -> None:
        line = self.running_with(environ)
        logger.info(json.dumps({"event": "startup_switches", **line}, separators=(",", ":"), default=str))

        def on(values: Mapping[str, Any]) -> str:
            return ", ".join(f"{k}={'on' if v is True else 'off' if v is False else v}" for k, v in values.items()) \
                or "none"
        summary = (f"server started: features {on(line['features'])}; switches {on(line['switches'])}; "
                   f"secrets set: {', '.join(line['secrets_set']) or 'none'}")
        try:
            assert self.store is not None
            await self.store.save(SecurityEvent(action="server_started", user_name="SYSTEM",
                                                detail={**line, "summary": summary}), level="INFO")
        except Exception:  # noqa: BLE001 — a log row never stops the server starting
            logger.exception("could not write the start-up row to the security log")


__all__ = ["NOT_SECRETS", "SECRET_PATTERNS", "SecurityLog", "SecurityLogRecordMixin", "SqlSecurityLogStore", "describe",
           "secrets_set"]
