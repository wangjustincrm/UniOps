"""Who is asked for the e-mailed sign-in code (the second step, second_step.py): the company's mode and each person's
flag (base05_sign_in_code).

- **The ceiling** stays the server's: the feature `IDENTITY_EMAIL_CODE` (its environment, and a mailer). Off there:
  nobody is asked, whatever is stored here.
- **The company's mode** (`identity_sign_in_code`, one row): `off` (nobody), `per_user` (the people whose flag is
  set), `everyone`. No row, or a mode this code does not know, reads as `everyone`: more checking, never less. Every
  database starts at `everyone`; "per user" is chosen on purpose. Read: `identity.provider.read`; changed, with a
  reason: `identity.provider.sign_in_code` (audited, `sign_in_code_mode_changed`).
- **A person's flag** ("Ask for a sign-in code", `identity_users.ask_sign_in_code`): read with `identity.users.read`,
  set with `identity.users.manage` and a reason (audited, `user_sign_in_code_changed`). Turning it ON may be done to
  anyone, yourself too (it only asks more). Turning it OFF is refused on yourself (`sign_in_code.self`: another
  administrator does it) and on a person who holds a key you lack (`sign_in_code.escalation`), as Unlock is. A
  change that changes nothing writes nothing.
- **Your own** (`GET/PUT /identity/me/sign-in-code`, no key: anyone signed in): you may turn it ON for yourself,
  never off; refused without an e-mail address (`sign_in_code.no_email`) and, as every identity write, during
  Login-as. Audited, the same event, with you as the one who did it.
- A person who is asked and has no e-mail address is refused at sign-in with the code step's own words (`no_email`).
- Changing either ends nothing: no session, no Login-as, no rights stamp (the flag is not a right). After turning it
  ON, the screen offers "End their sessions" (a session open before goes on without a code).
"""
from __future__ import annotations

from typing import Any, Literal

from fastapi import Depends
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select, text

from uniops_base.authorization import requires
from uniops_base.errors import BusinessError
from uniops_base.identity.models import SIGN_IN_CODE_MODES, SignInCodeSetting, User
from uniops_base.identity.permissions import USERS_MANAGE, USERS_READ
from uniops_base.identity.schemas import Reason
from uniops_base.identity.sign_in_admin import SignInAdminService, clean_reason
from uniops_base.routes import Router

PROVIDER_READ = "identity.provider.read"  # admin.py's (it imports this module)
PROVIDER_SIGN_IN_CODE = "identity.provider.sign_in_code"
Mode = Literal["off", "per_user", "everyone"]
SAFE = "everyone"
_MODE = text("SELECT mode FROM identity_sign_in_code WHERE id = 1")


def known(mode: str | None) -> str:
    """The stored mode as it counts: one it does not know (or none) is everyone."""
    return mode if mode in SIGN_IN_CODE_MODES else SAFE


async def stored_mode(connection: Any) -> str:
    """The company's mode, on any connection or session (the sign-in reads it on its own connection)."""
    return known((await connection.execute(_MODE)).scalar_one_or_none())


def asked(server_allows: bool, mode: str, flag: bool) -> bool:
    """Whether a person is asked for the code: the server's ceiling, then the mode, then (per user) their flag."""
    return server_allows and (mode == "everyone" or (mode == "per_user" and flag))


class SignInCodeMode(BaseModel):
    mode: Mode
    server_allows: bool  # IDENTITY_EMAIL_CODE: off on the server, nobody is asked whatever the mode
    effective: Mode      # what counts now: "off" while the server does not allow it


class SetSignInCodeMode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode
    reason: Reason = ""


class PersonSignInCode(BaseModel):
    user_id: int
    ask: bool            # the person's flag
    asked: bool          # whether they are asked now (the server, the mode, the flag)
    mode: Mode
    server_allows: bool
    has_email: bool      # asked without one: refused at sign-in


class SetPersonSignInCode(BaseModel):
    model_config = ConfigDict(extra="forbid")
    ask: bool
    reason: Reason = ""


class SignInCodeService(SignInAdminService):
    def _server_allows(self) -> bool:
        from uniops_base.identity.provider.endpoints import hosted_provider
        provider = hosted_provider(self.app)
        return provider is not None and provider.second_step.on()

    async def _mode(self) -> SignInCodeMode:
        mode, allows = await stored_mode(self.s), self._server_allows()
        return SignInCodeMode(mode=mode, server_allows=allows, effective=mode if allows else "off")

    @requires(PROVIDER_READ)
    async def mode(self) -> SignInCodeMode:
        return await self._mode()

    @requires(PROVIDER_SIGN_IN_CODE)
    async def set_mode(self, data: SetSignInCodeMode) -> SignInCodeMode:
        from uniops_base.identity.services import told
        reason = clean_reason(data.reason)
        row = await self.s.get(SignInCodeSetting, 1, with_for_update=True)
        before = known(row.mode if row is not None else None)
        if before == data.mode:
            return await self._mode()  # nothing changed: no audit row, no event
        self.audit_reason(reason)
        if row is None:
            self.s.add(SignInCodeSetting(id=1, mode=data.mode))
        else:
            row.mode = data.mode
        await self.s.flush()
        await told(self, "sign_in_code_mode_changed", mode_from=before, mode_to=data.mode)
        return await self._mode()

    async def _person(self, user: User) -> PersonSignInCode:
        m = await self._mode()
        return PersonSignInCode(user_id=user.id, ask=user.ask_sign_in_code, mode=m.mode, server_allows=m.server_allows,
                                asked=asked(m.server_allows, m.mode, user.ask_sign_in_code),
                                has_email=bool((user.email or "").strip()))

    @requires(USERS_READ)
    async def person(self, user_id: int) -> PersonSignInCode:
        return await self._person(await self._user(user_id))

    @requires(USERS_MANAGE)
    async def set_person(self, user_id: int, data: SetPersonSignInCode) -> PersonSignInCode:
        from uniops_base.identity.services import told
        user = await self._user(user_id, lock=True)
        reason = clean_reason(data.reason)
        if user.ask_sign_in_code == data.ask:
            return await self._person(user)  # nothing changed: no audit row, no event
        if not data.ask:  # only asks less: as Unlock, never on yourself or on someone stronger
            await self._may_act_on(user, self_code="sign_in_code.self",
                                   self_message="you cannot stop being asked for a sign-in code yourself: another "
                                                "administrator has to",
                                   escalation_code="sign_in_code.escalation")
        self.audit_reason(reason)
        user.ask_sign_in_code = data.ask
        await self.s.flush()
        await told(self, "user_sign_in_code_changed", user, ask=data.ask)
        return await self._person(user)


    # ── your own ──────────────────────────────────────────────────────────────────────────────────────────────────
    async def _me(self, *, lock: bool = False) -> User:
        uid = self.uow.actor.user_id
        if uid is None:
            raise BusinessError("sign_in_code.nobody", "sign in first", status_code=401)
        user = await self.s.scalar(select(User).where(User.user_id == uid).with_for_update() if lock
                                   else select(User).where(User.user_id == uid))
        if user is None:
            raise BusinessError("sign_in_code.nobody", "sign in first", status_code=401)
        return user

    async def mine(self) -> PersonSignInCode:
        """No key: anyone may see whether they are asked."""
        return await self._person(await self._me())

    async def ask_me(self) -> PersonSignInCode:
        """ON only, for yourself: it only asks more. Without an address you could no longer sign in: refused."""
        from uniops_base.identity.services import told
        user = await self._me(lock=True)
        if not (user.email or "").strip():
            raise BusinessError("sign_in_code.no_email", "you have no e-mail address for the code: ask an "
                                "administrator to add one first", status_code=409)
        if user.ask_sign_in_code:
            return await self._person(user)
        self.audit_reason("asked for it themselves")
        user.ask_sign_in_code = True
        await self.s.flush()
        await told(self, "user_sign_in_code_changed", user, ask=True)
        return await self._person(user)


def sign_in_code_router(app: Any) -> Router:
    r = Router(prefix="/identity", tags=["identity"])
    get_uow = app.get_uow

    @r.get("/sign-in-code", response_model=SignInCodeMode)
    async def mode(u: Any = Depends(get_uow)):  # noqa: B008
        return await SignInCodeService(u, app).mode()

    @r.put("/sign-in-code", response_model=SignInCodeMode)
    async def set_mode(data: SetSignInCodeMode, u: Any = Depends(get_uow)):  # noqa: B008
        return await SignInCodeService(u, app).set_mode(data)

    @r.get("/me/sign-in-code", response_model=PersonSignInCode)
    async def mine(u: Any = Depends(get_uow)):  # noqa: B008
        return await SignInCodeService(u, app).mine()

    @r.put("/me/sign-in-code", response_model=PersonSignInCode)
    async def ask_me(u: Any = Depends(get_uow)):  # noqa: B008
        return await SignInCodeService(u, app).ask_me()

    @r.get("/users/{id}/sign-in-code", response_model=PersonSignInCode)
    async def person(id: int, u: Any = Depends(get_uow)):  # noqa: B008
        return await SignInCodeService(u, app).person(id)

    @r.put("/users/{id}/sign-in-code", response_model=PersonSignInCode)
    async def set_person(id: int, data: SetPersonSignInCode, u: Any = Depends(get_uow)):  # noqa: B008
        return await SignInCodeService(u, app).set_person(id, data)

    return r
