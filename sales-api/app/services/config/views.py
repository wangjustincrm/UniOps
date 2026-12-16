"""Saved views of the Sales lists (design §13.19): the platform's ViewService
on `sales_user_views`, for the lists below — keyed by each list's path, as
the client knows it. The same lists have table settings (platform/table_settings.py) on `sales_table_settings`,
changed by whoever may change the configuration."""
from __future__ import annotations

from app.models.records import TableSetting, UserView
from app.platform.table_settings import TableSettingsService
from app.platform.views import ViewService
from app.services.config.connections import ConnectionService
from app.services.inventory.items import DcRoutingService, ItemService, PartnerCodeService
from app.services.system.audit_logs import AuditLogService, EntityChangeService
from app.services.system.operations import DocumentService, LogService, RunService
from app.services.orders.order_views import OrderService
from app.services.config.partners import PartnerService
from app.services.payments.payment_list import PaymentRowService
from app.services.invoicing.invoice_views import InvoiceService
from app.services.inventory.lots import ShippedService
from app.services.payments.settlement_list import SettlementRowService
from app.services.outbound.shadow import ShadowMatchService
from app.services.inventory.transfer_views import TransferService
from app.services.inventory.warehouses import WarehouseService

LISTS = {
    "config/partners": PartnerService, "config/items": ItemService, "config/partner-codes": PartnerCodeService,
    "config/dc-routing": DcRoutingService, "config/connections": ConnectionService, "orders": OrderService,
    "documents": DocumentService, "runs": RunService, "log": LogService, "shadow-matches": ShadowMatchService,
    "invoices": InvoiceService, "config/warehouses": WarehouseService, "transfers": TransferService, "payments": PaymentRowService,
    "settlements": SettlementRowService, "audit-logs": AuditLogService, "entity-changes": EntityChangeService,
    "shipped": ShippedService,
}


class SalesViewService(ViewService):
    model = UserView
    lists = LISTS


class SalesTableSettingsService(TableSettingsService):
    model = TableSetting
    lists = LISTS
    write_permission = "sales.config"
