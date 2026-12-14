"""Auditing (≈ ABP's Volo.Abp.Auditing, user 2026-11-23): the audit log of each request and background scope, its
contributors, its store and the switches. See scope.py for the shape and the patterns."""
from uniops_base.auditing.contributors import AuditLogContributor, add_contributor, contributors
from uniops_base.auditing.decorators import audited, disable_auditing
from uniops_base.auditing.middleware import AuditingMiddleware, RequestLineContributor
from uniops_base.auditing.scope import AuditLogAction, AuditLogInfo, AuditScope, begin_scope, current_scope, should_save
from uniops_base.auditing.store import AuditingStore, InMemoryAuditingStore, NullAuditingStore, current_store, use_store

add_contributor(RequestLineContributor())  # built in: the stdout line of a request

__all__ = ["AuditLogAction", "AuditLogContributor", "AuditLogInfo", "AuditScope", "AuditingMiddleware", "AuditingStore",
           "InMemoryAuditingStore", "NullAuditingStore", "add_contributor", "audited", "begin_scope", "contributors",
           "current_scope", "current_store", "disable_auditing", "should_save", "use_store"]
