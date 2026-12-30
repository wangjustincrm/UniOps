"""Sets up the Amazon channel's configuration (Amazon channel, user 2026-12-17; plan §7): what a person would make on
the Configuration pages, made through the same services those pages call (their rules, their audit — as the system,
with this script's reason; customer tree filing as for any partner). Idempotent: what is already there is left as
it is (a person may have edited it since) and reported.

- partner AmazonCA "Amazon CA" (abbreviation AMZ): channel AMAZON, settlement MARKETPLACE, invoice NONE, no DC routing;
- its buyer parts (Amazon's seller SKUs) → items, with the unit each is sold in (a case of 6 is CASE);
- two connections, both read-only with Read on and **no cursor** (nothing is read until a person sets where to start,
  as with every connection): "Amazon CA" (AMAZON: orders) and "Amazon settlements" (AMAZON_SETTLEMENT).
  Their secrets are the server's environment variables SALES_SECRET_AMAZON_CLIENT_ID / _CLIENT_SECRET /
  _REFRESH_TOKEN (never stored here).

    python -m app.scripts.setup_amazon            # dry run: what it would make, nothing written
    python -m app.scripts.setup_amazon --apply
"""
from __future__ import annotations

from typing import Any

from sqlalchemy import select

from app.integrations.amazon import HOSTS
from app.models.config import Connection, Item, ItemPartnerCode, Partner
from app.platform.actors import SYSTEM_ACTOR
from app.scripts.base import ScriptArgs, script_main
from app.schemas.connections import ConnectionCreate
from app.schemas.items import PartnerCodeCreate
from app.schemas.partners import PartnerCreate
from app.services.config.connections import ConnectionService
from app.services.config.partners import PartnerService
from app.services.inventory.items import PartnerCodeService

REASON = "Amazon channel set up (app/scripts/setup_amazon.py)"
PARTNER = PartnerCreate(code="AmazonCA", name="Amazon CA", abbrev="AMZ", channel="AMAZON", settlement_mode="MARKETPLACE",
                        sending_mode="AUTOMATIC", delay_minutes=0, invoice_method="NONE", dc_routing_required=False)
# Amazon's seller SKU → (item, the unit it is sold in). 70-0LRZ-K3CX is left out: it is only in reimbursement lines.
BUYER_PARTS: dict[str, tuple[str, str]] = {
    "RN-60MN-OSI8": ("CF0092", "EA"),
    "T7-7AH6-4VR4": ("CF0092", "CASE"),
    "NF-A1WB-VM03": ("CF0093", "EA"),
    "FS-F95S-RCD1": ("CF0102", "EA"),
    "8Z-85L0-QSC8": ("CF0103", "EA"),
}
HOST = HOSTS[0]
SECRET = "SALES_SECRET_AMAZON"
CONNECTIONS = (
    ConnectionCreate(name="Amazon CA", kind="AMAZON", host=HOST, after_read="LEAVE", secret_name=SECRET,
                     partner_code=PARTNER.code),
    ConnectionCreate(name="Amazon settlements", kind="AMAZON_SETTLEMENT", host=HOST, after_read="LEAVE", secret_name=SECRET),
)


# The pages' services, run by this script as the system (they refuse the system actor otherwise): the same
# validation, the same build, the same audit.
class _Partners(PartnerService):
    system_allowed = True


class _PartnerCodes(PartnerCodeService):
    system_allowed = True


class _Connections(ConnectionService):
    system_allowed = True


async def run(uow_factory, *, apply: bool) -> dict[str, Any]:
    made: dict[str, list[str]] = {"partner": [], "buyer_parts": [], "connections": []}
    kept: dict[str, list[str]] = {"partner": [], "buyer_parts": [], "connections": []}
    async with uow_factory(SYSTEM_ACTOR, reason=REASON) as u:
        s = u.session
        missing_items = sorted({i for i, _ in BUYER_PARTS.values()} - set((await s.execute(
            select(Item.item_code).where(Item.item_code.in_([i for i, _ in BUYER_PARTS.values()])))).scalars()))
        if missing_items:
            raise SystemExit(f"items not in the Item Master: {', '.join(missing_items)}")
        if (await s.execute(select(Partner.id).where(Partner.code == PARTNER.code))).scalar_one_or_none() is None:
            made["partner"].append(PARTNER.code)
            if apply:
                await _Partners(u).create(PARTNER)
        else:
            kept["partner"].append(PARTNER.code)
        have = set((await s.execute(select(ItemPartnerCode.buyer_part).where(
            ItemPartnerCode.partner_code == PARTNER.code))).scalars())
        for part, (item, unit) in BUYER_PARTS.items():
            if part in have:
                kept["buyer_parts"].append(part)
                continue
            made["buyer_parts"].append(f"{part} → {item} {unit}")
            if apply:
                await _PartnerCodes(u).create(PartnerCodeCreate(partner_code=PARTNER.code, buyer_part=part, item_code=item, unit=unit))
        kinds = set((await s.execute(select(Connection.kind).where(Connection.kind.in_([c.kind for c in CONNECTIONS])))).scalars())
        for c in CONNECTIONS:
            if c.kind in kinds:
                kept["connections"].append(c.name)
                continue
            made["connections"].append(f"{c.name} ({c.kind})")
            if apply:
                await _Connections(u).create(c)
        if apply:
            await u.commit()
    return {"made" if apply else "would_make": made, "already_there": kept,
            "next": "set each connection's start (cursor) on its page; see docs/sales/amazon-channel-plan.md (dev2 steps)"}


async def main(args: ScriptArgs) -> dict[str, Any]:
    from app.core.deps import uow_factory
    return await run(uow_factory, apply=args.apply)


if __name__ == "__main__":
    script_main(main)
