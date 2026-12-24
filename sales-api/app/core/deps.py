"""FastAPI dependency injection: DB session, unit of work, current user."""
import uuid
from collections.abc import AsyncGenerator
from dataclasses import replace
from typing import Annotated

from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import decode_token
from app.db.session import AsyncSessionLocal, get_session
from uniops_authz import has_permission

from app.core.permissions import SALES_PERMISSION_DEFINITIONS
from app.models.records import AuditRecord
from app.platform.principal import ensure_active
from app.platform.request_log import note_actor
from app.services.system import security_log  # noqa: F401 — registers the refusal listener (≈ ABP SecurityLog)
from app.platform.actors import Actor, actor_from_token
from app.platform.audit import AuditTrail
from app.platform.uow import SqlAlchemyUnitOfWork, UnitOfWorkFactory

bearer_scheme = HTTPBearer()

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_current_user_payload(
    credentials: Annotated[HTTPAuthorizationCredentials, Depends(bearer_scheme)],
) -> dict:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    try:
        payload = decode_token(credentials.credentials)
    except JWTError:
        raise credentials_exception
    if payload.get("type") != "access":
        raise credentials_exception
    # A valid token is not enough: its user must still be active (platform/principal.py, ≈ ABP; user 2026-11-24).
    try:
        user_id = uuid.UUID(str(payload.get("sub")))
    except ValueError:
        raise credentials_exception
    await ensure_active(user_id, payload)
    return payload


CurrentUserPayload = Annotated[dict, Depends(get_current_user_payload)]


# ── unit of work per request (design §13.4) ──────────────────────────────────
# Unlike get_session above (which commits when the request ends), this never
# commits: a write route does, once, when its endpoint returned and before the
# answer is built (platform/routes.py); leaving without it rolls back. Every flush of
# an Audited row writes sales_audit (FR-OB-53).
#
# Permissions are checked by the services (app/platform/authorization.py)
# through this checker: the UniOps role matrix, the same admission rule as
# packages/authz require_permission (system_admin passes; otherwise the
# user's role union must grant the key).


async def check_permission(session: AsyncSession, actor: Actor, key: str) -> bool:
    """Whether `key` counts for `actor`: defined in Sales' permission definitions (an unknown key is denied), every key
    of its parent chain granted in identity, each one's feature on, and — for an external principal — allowed to
    external principals (app/core/permissions.py, platform/permissions.py)."""
    if actor.user_id is None or not actor.role:
        return False

    # One identity answer per (person, key) for the unit's session: a child asks for its parent too (sales.read), and a
    # page asks for several keys — sales.read is asked once, not once per key.
    memo: dict = session.info.setdefault("_identity_grants", {}) if session is not None else {}

    async def granted(k: str) -> bool:
        mk = (actor.user_id, actor.role, k)
        if mk not in memo:
            memo[mk] = await has_permission(session, actor.user_id, actor.role, k)
        return memo[mk]

    return await SALES_PERMISSION_DEFINITIONS.is_granted(
        key, granted=granted, feature_on=_feature_on, external=getattr(actor, "external", False))


def _feature_on(name: str) -> bool:
    from app.core.config import settings as app_settings
    from app.services.config.features import FEATURES  # late: the features module reads the settings registry
    return FEATURES.effective(name, app_settings)


_names: dict[uuid.UUID, str] = {}


async def named(actor: Actor) -> Actor:
    """A token with no name, email or full name gives the person's id as their name: every "by" (audit, log,
    resolved by, created by) would show an id. Their full name is read once from the users table instead;
    unreadable (a test schema without it) → the id stays."""
    if actor.user_id is None or actor.name != str(actor.user_id):
        return actor
    if actor.user_id not in _names:
        try:
            from app.integrations.epms_users import USERS
            async with AsyncSessionLocal() as s:
                row = (await s.execute(select(USERS.c.full_name, USERS.c.email).where(USERS.c.id == actor.user_id))).first()
            _names[actor.user_id] = (row and (row.full_name or row.email)) or str(actor.user_id)
        except Exception:  # noqa: BLE001 — a name never stops a request
            return actor
    return replace(actor, name=_names[actor.user_id])


def make_get_uow(factory: UnitOfWorkFactory):
    async def get_uow(payload: CurrentUserPayload) -> AsyncGenerator[SqlAlchemyUnitOfWork, None]:
        actor = await named(actor_from_token(payload))
        note_actor(actor)  # the request log names the person
        async with factory(actor) as uow:
            yield uow
    return get_uow


uow_factory = UnitOfWorkFactory(
    AsyncSessionLocal, permissions=check_permission, audit=AuditTrail(AuditRecord),
)

from app.services.config.customer_tree import wire as wire_customer_tree  # noqa: E402 — after the factory it wires

wire_customer_tree(uow_factory)  # every order written is filed under the customer and geography trees (sales37)


def get_uow_factory() -> UnitOfWorkFactory:
    """The app's factory; tests override this with one bound to a *_test database."""
    return uow_factory


async def get_uow(
    payload: CurrentUserPayload,
    factory: Annotated[UnitOfWorkFactory, Depends(get_uow_factory)],
) -> AsyncGenerator[SqlAlchemyUnitOfWork, None]:
    actor = await named(actor_from_token(payload))
    note_actor(actor)  # the request log names the person
    async with factory(actor) as uow:
        yield uow


UoWDep = Annotated[SqlAlchemyUnitOfWork, Depends(get_uow)]
