"""L6.2 services: application services and wire DTOs (CORE §4.6), stage-1 subset."""

from .crud import (SYSTEM_FIELDS, ApplicationService, CrudAppService, ReadOnlyAppService, RecordActionDef, ServiceDeps,
                   check_reason, record_action)
from .integration import Connection, IntegrationService, authorize, connect, internal_only
from .idempotency import IDEMPOTENCY_HEADER, IdempotencyRecord, Keyed, Stored, check_key, request_hash
from .history import ChangeOut, ChangeSetOut, PartRefOut, page_args
from .lines import LINES, LineCreateIn, LinesCreate, LinesPatch, LineUpdateIn, line_errors
from .dtos import (REFUSAL_CODES, ActionResultDto, AuditedEntityDto, CreationAuditedEntityDto, EntityDto, HasVersionDto, PagedResultDto,
                   RefOut, RevealIn, RevealOut)

__all__ = ["ActionResultDto", "ApplicationService", "ChangeOut", "ChangeSetOut", "PartRefOut", "page_args", "AuditedEntityDto", "Connection", "CreationAuditedEntityDto", "CrudAppService",
           "EntityDto", "HasVersionDto", "IDEMPOTENCY_HEADER", "IdempotencyRecord", "Keyed", "Stored", "check_key", "request_hash", "IntegrationService", "LINES", "LineCreateIn", "LineUpdateIn", "LinesCreate", "LinesPatch", "PagedResultDto", "REFUSAL_CODES", "ReadOnlyAppService",
           "RecordActionDef", "RefOut", "RevealIn", "RevealOut", "SYSTEM_FIELDS",
           "ServiceDeps", "authorize", "check_reason", "connect", "internal_only", "line_errors",
           "record_action"]
