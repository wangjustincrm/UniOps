"""Imports Amazon settlement files downloaded from Seller Central (Payments → All statements → Download flat file V2):
the settlements older than the ~90 days the Reports API lists (Amazon channel, user 2026-12-17; plan §11 Q6).

The same file as the report the connection reads, so the same way in: each file is stored as it came (GATEWAY_REPORT,
identical bytes once), parsed by the same parser (refused unless its lines add up to its total) and applied by the
same `apply_settlement` to the AMAZON_SETTLEMENT connection's settlements; then its transactions are linked to the
Amazon orders Sales has (by amazon-order-id). Applying a settlement again changes nothing. Nothing is asked of Amazon.

    python -m app.scripts.import_amazon_settlements FILE_OR_FOLDER ...           # dry run: parse and add up, nothing written
    python -m app.scripts.import_amazon_settlements FILE_OR_FOLDER ... --apply     # automatic runs off, shadow off (as every import)
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

from sqlalchemy import select

from app.domain.amazon_settlement import SettlementFileError, parse_settlement
from app.models.config import Connection
from app.platform.actors import SYSTEM_ACTOR
from app.platform.clock import utc_now
from app.scripts.base import ScriptArgs, script_main
from app.scripts.import_zoho_history import refuse_unless_quiet
from app.services.intake.amazon_settlements import AmazonSettlements, apply_settlement, store_report
from app.services.system import oplog

STEP = "amazon settlements import"


def files_of(paths: list[str]) -> list[Path]:
    out: list[Path] = []
    for p in map(Path, paths):
        out += sorted(x for x in p.iterdir() if x.is_file() and x.suffix.lower() in (".txt", ".tsv")) if p.is_dir() else [p]
    return out


async def run(uow_factory, paths: list[str], *, apply: bool, clock=utc_now) -> dict[str, Any]:
    if apply:
        await refuse_unless_quiet(uow_factory)
    async with uow_factory(SYSTEM_ACTOR) as u:
        conn = (await u.session.execute(select(Connection).where(Connection.kind == "AMAZON_SETTLEMENT")
                                        .order_by(Connection.active.desc(), Connection.id).limit(1))).scalar_one_or_none()
    if conn is None:
        raise SystemExit("no AMAZON_SETTLEMENT connection: run app.scripts.setup_amazon --apply first")
    done: list[dict[str, Any]] = []
    refused: list[dict[str, str]] = []
    for f in files_of(paths):
        data = f.read_bytes()
        try:
            sf = parse_settlement(data)
        except SettlementFileError as e:
            refused.append({"file": f.name, "why": str(e)})
            continue
        row = {"file": f.name, "settlement": sf.settlement_id, "deposit": sf.deposit.date().isoformat() if sf.deposit else None,
               "total": str(sf.total), "transactions": len(sf.transactions())}
        if apply:
            doc_id = await store_report(uow_factory, conn.id, data, f"Amazon settlement file {f.name}")
            async with uow_factory(SYSTEM_ACTOR) as u:
                changed, _ = await apply_settlement(u, conn.id, sf, document_id=doc_id, report=None, now=clock())
                await oplog.write(u.session, "INFO", STEP, f"Amazon settlement {sf.settlement_id} imported from {f.name}",
                                  connection_id=conn.id, document_id=doc_id)
                await u.commit()
            row["changed"] = changed
        done.append(row)
    linked = await AmazonSettlements(uow_factory=uow_factory, gateway=None, clock=clock).match(conn.id) if apply else 0
    return {"connection": conn.name, "settlements": done, "refused": refused, "linked_later": linked}


async def main(args: ScriptArgs) -> dict[str, Any]:
    from app.core.deps import uow_factory
    if not args.positional:
        raise SystemExit("give the settlement files (or a folder of them)")
    return await run(uow_factory, args.positional, apply=args.apply)


if __name__ == "__main__":
    script_main(main)
