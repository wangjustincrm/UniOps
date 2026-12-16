"""The SQL audit store (audit-log note §3.1, ≈ ABP's AuditingStore over AbpAuditLogs): the module gives its two tables (auditing/models.py mixins, its own names), the store writes a log and its
actions in a session of its own (≈ ABP's UnitOfWorkManager.Begin(true)), so the log of a failed request is kept
although the request rolled back. Action parameters are masked as written (sensitive.mask_parameters)."""
from __future__ import annotations

import uuid
from typing import Any

from uniops_base.auditing.scope import AuditLogInfo
from uniops_base.sensitive import mask_parameters


def _uuid(v: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(v)) if v else None
    except ValueError:
        return None


class SqlAuditingStore:
    def __init__(self, session_factory: Any, log_model: type, action_model: type) -> None:
        self.session_factory = session_factory
        self.log_model = log_model
        self.action_model = action_model

    async def save(self, log: AuditLogInfo) -> None:
        async with self.session_factory() as s:
            s.add(self.log_model(
                id=log.id, kind=log.kind, name=log.name, application_name=log.application_name or None,
                correlation_id=log.correlation_id, user_id=_uuid(log.user_id), user_name=log.user_name, role=log.role,
                impersonator_user_id=_uuid(log.impersonator_user_id), impersonator_name=log.impersonator_name,
                client_ip=log.client_ip, network_zones=list(log.network_zones) or None,
                browser_info=log.browser_info, http_method=log.http_method, url=log.url, route=log.route,
                http_status=log.http_status, execution_time=log.execution_time,
                execution_duration_ms=log.execution_duration_ms, error_code=log.error_code,
                exceptions="\n\n".join(log.exceptions) or None, comments=log.comments or None,
                entity_changes=log.entity_changes, extra=log.extra or None))
            await s.flush()
            for a in log.actions:
                s.add(self.action_model(audit_log_id=log.id, service_name=a.service_name, method_name=a.method_name,
                                        parameters=mask_parameters(a.service_name, a.parameters),
                                        execution_time=a.execution_time,
                                        execution_duration_ms=a.execution_duration_ms))
            await s.commit()
