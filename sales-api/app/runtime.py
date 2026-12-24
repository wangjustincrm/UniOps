"""The running module's long-lived objects, built once (design §13.14): the
gateways, the intake, the scheduled cycle and the background-task holder.
The API reaches them through `get_runtime` (overridden in tests); the
lifespan starts the cycle's loop only when SALES_SCHEDULER_ENABLED is true.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from app.container import Container, RefusalRecord, build_container
from app.integrations.sftp import AsyncsshSftp
from app.integrations.email import SmtpEmail
from app.integrations.shopify import HttpShopify
from app.integrations.authorize_net import HttpAuthorizeNet
from app.integrations.amazon import HttpAmazon
from app.integrations.paypal import HttpPayPal
from app.models.documents import Run
from app.models.records import OutboxRecord
from app.platform.jobs import Background
from app.platform.outbox import Outbox, OutboxWorker
from app.services.outbound.outbound import FULFILL_AT_997, SEND_940, Outbound940
from app.services.system import oplog
from app.services.intake.cycle import SalesScheduler
from app.services.intake.edi_intake import EdiIntake
from app.services.intake.intake import Intake
from app.services.outbound.shadow import ShadowRun
from app.services.invoicing.invoicing import INTERNAL_COPY, SEND_INVOICE, Invoicing
from app.services.inventory.transfers import SEND_943, Transfers
from app.services.outbound.shipments import CLOSE, CLOSE_AT_997, FULFILL, Shipments
from app.services.intake.shopify_intake import ShopifyIntake
from app.services.intake.gateway_intake import AuthorizeNetIntake
from app.services.intake.amazon_intake import AmazonIntake
from app.services.intake.amazon_settlements import AmazonSettlements
from app.services.intake.paypal_intake import PayPalIntake
from app.services.config.notifications import NOTIFY_EMAIL, email_kind
from app.services.system.problems import hook_failed, task_service


@dataclass
class Runtime:
    container: Container
    uow_factory: Any
    intake: Intake
    shopify_intake: ShopifyIntake
    edi_intake: EdiIntake
    scheduler: SalesScheduler
    background: Background
    outbound: Outbound940 | None = None
    shipments: Shipments | None = None
    invoicing: Invoicing | None = None
    transfers: Transfers | None = None
    tasks: Any = None
    gateway_intake: AuthorizeNetIntake | None = None
    paypal_intake: PayPalIntake | None = None
    amazon_intake: AmazonIntake | None = None
    amazon_settlements: AmazonSettlements | None = None


def build_runtime(settings: Any, uow_factory: Any, *, sftp: Any = None, shopify: Any = None,
                  authorize_net: Any = None, paypal: Any = None, amazon: Any = None) -> Runtime:
    async def refusal_sink(r: RefusalRecord) -> None:  # the "would have written" row (§5.5)
        await oplog.write_alone(uow_factory, "WARNING", "guard", r.message, context=r.context)

    container = build_container(
        settings,
        real_sftp=lambda: AsyncsshSftp(allowed_hosts=settings.sftp_allowed_hosts, secret=os.environ.get),
        real_shopify=lambda: HttpShopify(secret=os.environ.get),
        real_authorize_net=lambda: HttpAuthorizeNet(secret=os.environ.get),
        real_paypal=lambda: HttpPayPal(secret=os.environ.get),
        real_amazon=lambda: HttpAmazon(secret=os.environ.get),
        real_email=lambda: SmtpEmail(
            host=getattr(settings, "SALES_SMTP_HOST", ""), port=getattr(settings, "SALES_SMTP_PORT", 587),
            username=getattr(settings, "SALES_SMTP_USER", "") or None,
            password=lambda: os.environ.get("SALES_SECRET_SMTP"), sender=getattr(settings, "SALES_SMTP_FROM", ""),
            starttls=getattr(settings, "SALES_SMTP_STARTTLS", True)),
        refusal_sink=refusal_sink,
    )
    if sftp is not None:
        container.sftp = sftp
    if shopify is not None:
        container.shopify = shopify
    if authorize_net is not None:
        container.authorize_net = authorize_net
    if paypal is not None:
        container.paypal = paypal
    if amazon is not None:
        container.amazon = amazon
    tasks = task_service(container.notify_tasks)
    intake = Intake(uow_factory=uow_factory, sftp=container.sftp, tasks=tasks)
    shopify_intake = ShopifyIntake(uow_factory=uow_factory, shopify=container.shopify, tasks=tasks)
    edi_intake = EdiIntake(uow_factory=uow_factory, tasks=tasks)
    gateway_intake = AuthorizeNetIntake(uow_factory=uow_factory, gateway=container.authorize_net)
    paypal_intake = PayPalIntake(uow_factory=uow_factory, gateway=container.paypal)
    amazon_intake = AmazonIntake(uow_factory=uow_factory, amazon=container.amazon, tasks=tasks)
    amazon_settlements = AmazonSettlements(uow_factory=uow_factory, gateway=container.amazon)
    outbound = Outbound940(uow_factory=uow_factory, tasks=tasks, sftp=container.sftp)
    shadow = ShadowRun(uow_factory=uow_factory, outbound=outbound,
                       reference_dir=getattr(settings, "SALES_ZOHO_REFERENCE_DIR", "") or None)
    outbound.shadow = shadow
    shipments = Shipments(uow_factory=uow_factory, tasks=tasks, shopify=container.shopify, outbound=outbound, shadow=shadow)
    invoicing = Invoicing(uow_factory=uow_factory, tasks=tasks, sftp=container.sftp, email=container.email)
    transfers = Transfers(uow_factory=uow_factory, tasks=tasks, sftp=container.sftp, shadow=shadow)
    outbound.transfers = transfers
    worker = OutboxWorker(Outbox(OutboxRecord), {SEND_940: outbound.outbox_kind(), FULFILL: shipments.fulfill_kind(),
                                                 CLOSE: shipments.close_kind(), FULFILL_AT_997: shipments.fulfill_997_kind(),
                                                 CLOSE_AT_997: shipments.close_997_kind(), SEND_INVOICE: invoicing.outbox_kind(), INTERNAL_COPY: invoicing.internal_kind(),
                                                 SEND_943: transfers.outbox_kind(), NOTIFY_EMAIL: email_kind(container.email, lambda: getattr(settings, "internal_email_domains", frozenset()))},
                          uow_factory, on_hook_failed=hook_failed(tasks))
    scheduler = SalesScheduler(uow_factory=uow_factory, run_model=Run, intake=intake, outbox_worker=worker,
                               # Shadow compare retired (user 2026-11-13, step 1): no comparison runs; the shadow-run guards in
                               # the steps stay until step 2 (after go-live), off.
                               shopify_intake=shopify_intake, edi_intake=edi_intake, outbound=outbound, shadow=None,
                               shipments=shipments, invoicing=invoicing, transfers=transfers, tasks=tasks,
                               gateway_intake=gateway_intake, paypal_intake=paypal_intake, amazon_intake=amazon_intake,
                               amazon_settlements=amazon_settlements)
    return Runtime(container, uow_factory, intake, shopify_intake, edi_intake, scheduler, Background(), outbound, shipments,
                   invoicing, transfers, tasks, gateway_intake, paypal_intake, amazon_intake, amazon_settlements)


_runtime: Runtime | None = None


def get_runtime() -> Runtime:
    """The app's runtime (FastAPI dependency; tests override it)."""
    global _runtime
    if _runtime is None:
        from app.core.config import settings
        from app.core.deps import uow_factory
        # The switches as features (services/features.py): the guards read their effective value (env is the ceiling).
        from app.platform.features import FeatureSettingsView
        from app.services.config.features import FEATURES
        _runtime = build_runtime(FeatureSettingsView(settings, FEATURES), uow_factory)
    return _runtime
