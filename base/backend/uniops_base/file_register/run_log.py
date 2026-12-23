"""The run log (docs/design/file-register.md §3): what happened, in words, enough to find the cause. A line names its
run, its connection, its file and one record when it has them; inside a request its id goes into the context (one id
finds the request, a 500 and the line); the audit scope it was written in is kept (a run is a scope of its own).

Never an exception's own text, a remote server's reply or a secret: callers pass words (`readable()`) and an error's
TYPE in the context."""
from __future__ import annotations

from typing import Any

from uniops_base.actors import SYSTEM_ACTOR
from uniops_base.auditing.scope import current_scope
from uniops_base.file_register.models import LEVELS, MESSAGE_MAX
from uniops_base.request_log import current_request_id
from uniops_base.sentences import one_line


def entry(model: type, level: str, step: str, message: str, **kw: Any) -> Any:
    if level not in LEVELS:
        raise ValueError(f"a log level is one of {LEVELS}")
    context = dict(kw.pop("context", None) or {})
    if rid := current_request_id():
        context["request_id"] = rid
    scope = current_scope()
    return model(level=level, step=step, message=one_line(message, MESSAGE_MAX), context=context or None,
                 audit_log_id=scope.log.id if scope else None, **kw)


async def write(session: Any, model: type, level: str, step: str, message: str, **kw: Any) -> None:
    """In the caller's unit of work: it commits with the unit's own writes."""
    session.add(entry(model, level, step, message, **kw))
    await session.flush()


async def write_alone(uow_factory: Any, model: type, level: str, step: str, message: str, **kw: Any) -> None:
    """In a unit of its own: a failure, whose unit was rolled back."""
    async with uow_factory(SYSTEM_ACTOR) as uow:
        await write(uow.session, model, level, step, message, **kw)
        await uow.commit()
