"""AP reconciliation — where each of our invoices stands in NC.

This is the first layer above the NC mirror and it answers the question nobody
could answer before: for every payable we know about, is it on NC's books, is
it still open there, or did it never arrive?

Since NC is the book of record for balances (spec §10.1), "still open" is read
from `nc_ap_bill_lines.money_bal`, never from our own `paid_amount` — payments
are made in NC and never flow back, which is why 31 of our invoices worth
129,023.71 were still showing as unpaid on our side when NC had settled them.

Everything here is DERIVED ON READ. There is no reconciliation table to fall
out of date: the mirror is the state, this is a view over it.

Four rules, the first three straight from how NC actually stores things:

* **Match on the normalised invoice number, plus the supplier when we know it.**
  `vendors.erp_id` maps 700-for-700 onto `BD_SUPPLIER.code` (verified
  2026-09-21), so supplier is a real join key here, not a name comparison.
  When both sides carry a supplier code and the codes differ, the bill is NOT a
  match, whatever its number (FIN-APR-02, ISS-0380): invoice numbers are only
  unique within a supplier, and counting it would hide an invoice NC never got.
  The other supplier's bill is reported next to the invoice as a hint.
* **"No match" is never a conclusion on its own.** Before calling an invoice
  missing, look for the same supplier and the same amount under a *different*
  invoice number — that is how the two real NC keying errors were found
  (IN-22-1014809 keyed as IN-22-1011569; 508483 keyed as 50843). A checker
  that skips this step reports typos as missing money.
* **Drafts are not findings.** A draft that is not in NC is a draft, not a gap.
  The categories keep them separate rather than padding the alarm count.
* **Currencies are never mixed** (FIN-RL-06, ISS-0380): one total per currency,
  and no difference between two amounts in different currencies.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.plant_time import plant_today
from app.services.fx_rates import BASE, CURRENCY_ALIASES

# Category keys — stable, used by the API and the UI.
IN_NC_OPEN = "in_nc_open"                  # NC has it, still unpaid there →真欠
IN_NC_SETTLED = "in_nc_settled"            # NC has it and settled it
NO_MATCH = "missing_in_nc"                 # not in NC under any key we can find
INVOICE_NO_MISMATCH = "invoice_no_mismatch"  # same supplier + amount, different number
NOT_SUBMITTED = "not_submitted"            # our draft — expected to be absent
IN_NC_UNAPPROVED = "in_nc_unapproved"      # NC has a document, but never approved it

# The single source of truth for what the summary can report and the drill-down
# will accept. Hand-maintaining a second copy in the API layer is how a category
# ends up counted in the summary and 422-ing on click.
CATEGORIES = (NO_MATCH, IN_NC_UNAPPROVED, INVOICE_NO_MISMATCH,
              IN_NC_OPEN, IN_NC_SETTLED, NOT_SUBMITTED)

# Amount tolerance when matching by money instead of by number. NC and we both
# store 2dp, so this is a guard against representation noise, not fuzziness.
AMOUNT_EPSILON = "0.01"

# How far apart the two documents may be dated before "same supplier, same
# amount" stops being evidence of a keying error. Recurring charges — a monthly
# service fee, a standing rental — are the same amount every period, so without
# this the check reports every one of them as a typo. 120 days is wide enough to
# cover a late-keyed invoice and narrow enough to exclude the next cycle.
AMOUNT_MATCH_MAX_DAY_GAP = 120


@dataclass(frozen=True)
class ReconFilters:
    date_from: date | None = None
    date_to: date | None = None
    include_paid: bool = True

    def clause(self) -> tuple[str, dict]:
        where = ["i.status <> 'void'"]
        params: dict = {}
        if not self.include_paid:
            where.append("i.status <> 'paid'")
        if self.date_from:
            where.append("i.invoice_date >= :date_from")
            params["date_from"] = self.date_from
        if self.date_to:
            where.append("i.invoice_date <= :date_to")
            params["date_to"] = self.date_to
        return " and ".join(where), params


# The normalisation must match services/nc_ap_sync.normalise_invoice_no exactly,
# or half the mirror becomes unmatchable. Both sides: upper-case, all whitespace
# removed, empty treated as unknown.
_OURS_NORM = r"nullif(upper(regexp_replace(coalesce(i.vendor_invoice_number,''), '\s', '', 'g')), '')"


def _ccy(col: str) -> str:
    """SQL: the ISO code of a currency column, NULL when blank. One spelling per
    currency — our invoices say RMB, NC says CNY (FIN-FX-01)."""
    code = f"nullif(upper(btrim({col})), '')"
    aliases = " ".join(f"when '{a}' then '{iso}'" for a, iso in CURRENCY_ALIASES.items())
    return f"(case {code} {aliases} else {code} end)"


_BASE = f"""
with ours as (
    select i.id, i.ap_invoice_number, i.vendor_invoice_number,
           {_OURS_NORM} as inv_norm,
           -- blank = we do not know the NC supplier code
           nullif(btrim(v.erp_id), '') as erp_id,
           i.vendor_name, i.total_amount, i.paid_amount,
           i.currency, coalesce({_ccy('i.currency')}, '{BASE}') as ccy,
           i.invoice_date, i.due_date, i.status, i.po_number, i.source
      from ap_invoices i
      left join vendors v on v.id = i.vendor_id
     where {{where}}
),
-- One row per (invoice number, supplier, currency) as NC holds it. Grouped
-- because a single NC bill can carry the same invoice number on several lines.
-- Only documents NC actually stands behind. Matching against an unapproved
-- draft would report our invoice as "on NC's books" when NC never accepted it;
-- 13 of 149 matches were exactly that before this filter existed.
nc_inv as (
    select l.invoice_no_norm, l.supplier_code, {_ccy('b.currency')} as nc_ccy,
           sum(l.money_cr) as nc_money_cr,
           sum(l.money_bal) as nc_money_bal,
           min(l.bill_no) as nc_bill_no,
           count(*) as nc_lines
      from nc_ap_bill_lines l
      join nc_ap_bills b on b.id = l.bill_id
     where l.invoice_no_norm is not null
       and b.bill_status = 1 and b.approve_status = 1
     group by l.invoice_no_norm, l.supplier_code, {_ccy('b.currency')}
),
-- The same lookup over the documents NC did NOT approve. An invoice that only
-- matches here is a real finding of its own: finance raised the document and
-- then abandoned it, so the liability is neither on the books nor chased.
nc_inv_unapproved as (
    select l.invoice_no_norm, l.supplier_code, min(l.bill_no) as nc_bill_no
      from nc_ap_bill_lines l
      join nc_ap_bills b on b.id = l.bill_id
     where l.invoice_no_norm is not null
       and not (b.bill_status = 1 and b.approve_status = 1)
     group by l.invoice_no_norm, l.supplier_code
),
-- distinct on keeps this to exactly ONE row per invoice of ours. Without it a
-- number reused across suppliers would fan out and inflate every count in the
-- summary. A known, different supplier is no match at all; with a code missing
-- on either side the number alone decides. Ordering puts the supplier that
-- actually agrees first, then the bill in the invoice's own currency.
matched as (
    select distinct on (o.id) o.id,
           n.nc_bill_no, n.nc_money_cr, n.nc_money_bal, n.nc_lines,
           coalesce(n.nc_ccy, o.ccy) as nc_ccy,
           (o.erp_id is not null and n.supplier_code = o.erp_id) as supplier_agrees
      from ours o
      join nc_inv n on n.invoice_no_norm = o.inv_norm
                   and (o.erp_id is null or n.supplier_code is null
                        or n.supplier_code = o.erp_id)
     order by o.id,
              coalesce(o.erp_id is not null and n.supplier_code = o.erp_id, false) desc,
              (coalesce(n.nc_ccy, o.ccy) = o.ccy) desc,
              n.nc_bill_no
),
-- Judgement 2: the invoice is not findable by number, but the same supplier has
-- a line for exactly the same money, currency included (a blank NC currency is
-- not a difference). That is an NC keying error, not a gap.
by_amount as (
    select distinct on (o.id) o.id,
           l.bill_no as alt_bill_no,
           l.invoice_no as alt_invoice_no,
           l.money_cr as alt_money_cr,
           l.money_bal as alt_money_bal,
           l.bill_date::date as alt_bill_date,
           abs(l.bill_date::date - o.invoice_date) as alt_day_gap
      from ours o
      join nc_ap_bill_lines l
        on l.supplier_code = o.erp_id
      join nc_ap_bills ab
        on ab.id = l.bill_id and ab.bill_status = 1 and ab.approve_status = 1
       and abs(l.money_cr - o.total_amount) <= {AMOUNT_EPSILON}
       and coalesce({_ccy('ab.currency')}, o.ccy) = o.ccy
       and o.invoice_date is not null
       and l.bill_date is not null
       and abs(l.bill_date::date - o.invoice_date) <= {AMOUNT_MATCH_MAX_DAY_GAP}
     where o.erp_id is not null
       and not exists (select 1 from matched m where m.id = o.id)
     order by o.id, abs(l.bill_date::date - o.invoice_date)
),
unapproved as (
    select distinct on (o.id) o.id, n.nc_bill_no as unapproved_bill_no
      from ours o
      join nc_inv_unapproved n on n.invoice_no_norm = o.inv_norm
                              and (o.erp_id is null or n.supplier_code is null
                                   or n.supplier_code = o.erp_id)
     where not exists (select 1 from matched m where m.id = o.id)
     order by o.id, n.nc_bill_no
),
-- A hint, never a match: NC holds our number under a supplier we know is not
-- ours. Either a coincidence or NC booked it on the wrong supplier — a person
-- has to look. An approved bill is named before an abandoned one.
other_supplier as (
    select distinct on (o.id) o.id,
           l.bill_no as other_bill_no, l.supplier_code as other_supplier_code,
           coalesce(l.supplier_name, b.supplier_name) as other_supplier_name,
           coalesce(b.bill_status = 1 and b.approve_status = 1, false) as other_approved
      from ours o
      join nc_ap_bill_lines l on l.invoice_no_norm = o.inv_norm
                             and l.supplier_code <> o.erp_id
      join nc_ap_bills b on b.id = l.bill_id
     where not exists (select 1 from matched m where m.id = o.id)
     order by o.id, other_approved desc, l.bill_no
),
classified as (
    select o.*, u.unapproved_bill_no,
           m.nc_bill_no, m.nc_money_cr, m.nc_money_bal, m.nc_lines, m.supplier_agrees,
           m.nc_ccy, coalesce(m.nc_ccy <> o.ccy, false) as currency_differs,
           x.other_bill_no, x.other_supplier_code, x.other_supplier_name, x.other_approved,
           -- Judgement 7: same invoice number, same supplier, DIFFERENT money.
           -- The mirror image of invoice_no_mismatch, and invisible without it:
           -- an invoice in this state looks perfectly reconciled. Positive means
           -- NC billed MORE than we recorded, which is the direction almost all
           -- of them run — see amount_mismatches() for why that matters. NULL
           -- when NC billed in another currency: there is nothing to subtract.
           case when m.nc_bill_no is not null and m.nc_ccy = o.ccy
                then m.nc_money_cr - o.total_amount end as amount_gap,
           a.alt_bill_no, a.alt_invoice_no, a.alt_money_cr, a.alt_money_bal,
           a.alt_bill_date, a.alt_day_gap,
           case
             when o.status = 'draft'              then '{NOT_SUBMITTED}'
             when m.id is not null
                  and coalesce(m.nc_money_bal, 0) <> 0 then '{IN_NC_OPEN}'
             when m.id is not null                then '{IN_NC_SETTLED}'
             when a.id is not null                then '{INVOICE_NO_MISMATCH}'
             when u.id is not null                then '{IN_NC_UNAPPROVED}'
             else '{NO_MATCH}'
           end as category
      from ours o
      left join matched m on m.id = o.id
      left join by_amount a on a.id = o.id
      left join unapproved u on u.id = o.id
      left join other_supplier x on x.id = o.id
)
"""


async def summary(db: AsyncSession, f: ReconFilters) -> dict:
    """The first screen: how much money sits in each state, one total per
    currency. Our totals are in the invoice's currency, NC's in the NC bill's."""
    where, params = f.clause()
    sql = _BASE.format(where=where) + """
    select category, ccy, nc_ccy,
           count(*) as invoices,
           coalesce(sum(total_amount), 0) as our_total,
           coalesce(sum(total_amount - coalesce(paid_amount, 0)), 0) as our_outstanding,
           coalesce(sum(nc_money_bal), 0) as nc_open
      from classified
     group by category, ccy, nc_ccy
    """
    by_cat: dict[str, list] = {}
    for r in (await db.execute(text(sql), params)).mappings():
        by_cat.setdefault(r["category"], []).append(r)
    out = []
    for key in CATEGORIES:
        rows = by_cat.get(key, [])
        total = _per_currency((r["ccy"], r["our_total"]) for r in rows)
        outstanding = _per_currency((r["ccy"], r["our_outstanding"]) for r in rows)
        nc_open = _per_currency((r["nc_ccy"], r["nc_open"]) for r in rows if r["nc_ccy"])
        out.append({
            "category": key,
            "invoices": sum(int(r["invoices"]) for r in rows),
            "our_totals": [{"currency": c, "total": str(v), "outstanding": str(outstanding[c])}
                           for c, v in total.items()],
            "nc_open_totals": _amounts(nc_open),
        })
    return {"categories": out}


def _per_currency(pairs) -> dict:
    """(currency, amount) pairs -> {currency: sum}, CAD first then by code."""
    sums: dict = {}
    for ccy, amount in pairs:
        sums[ccy] = sums.get(ccy, 0) + amount
    return {c: sums[c] for c in sorted(sums, key=lambda c: (c != BASE, c))}


def _amounts(sums: dict) -> list[dict]:
    return [{"currency": c, "amount": str(v)} for c, v in sums.items()]


# Click-to-sort whitelist for items(): key -> SQL over the `classified` CTE.
# Fragments written here, never request text (the key is looked up, not
# interpolated). Each sorts what that column of ApReconciliationPage shows:
# the PO cell falls back to the unapproved NC bill number when there is no PO.
ITEM_SORT = {
    "ap_invoice_number": "ap_invoice_number",
    "vendor_name": "lower(nullif(vendor_name, ''))",
    "vendor_invoice_number": "lower(nullif(vendor_invoice_number, ''))",
    "total_amount": "total_amount",
    "invoice_date": "invoice_date",
    "due_date": "due_date",
    "po_number": "lower(coalesce(nullif(po_number, ''), unapproved_bill_no))",
    "nc_bill_no": "nc_bill_no",
    "nc_money_cr": "nc_money_cr",
    "nc_money_bal": "nc_money_bal",
    "alt_invoice_no": "lower(nullif(alt_invoice_no, ''))",
    "alt_bill_no": "alt_bill_no",
    "alt_day_gap": "alt_day_gap",
}
_ITEM_DEFAULT_ORDER = "total_amount desc nulls last, id"


async def items(db: AsyncSession, f: ReconFilters, category: str,
                limit: int = 200, offset: int = 0, order: str | None = None) -> dict:
    """The drill-down. Ordered by money, because that is the order they get
    worked in — unless the caller passes `order`, an ORDER BY body built by
    app.core.list_sort.order_sql from ITEM_SORT."""
    where, params = f.clause()
    params |= {"category": category, "limit": limit, "offset": offset}
    sql = _BASE.format(where=where) + """
    select id, ap_invoice_number, vendor_invoice_number, vendor_name, erp_id,
           total_amount, paid_amount, invoice_date, due_date, status, po_number,
           source, category, nc_bill_no, nc_money_cr, nc_money_bal, nc_lines,
           supplier_agrees, amount_gap, currency, ccy, nc_ccy, currency_differs,
           other_bill_no, other_supplier_code, other_supplier_name, other_approved,
           alt_bill_no, alt_invoice_no, alt_money_cr, alt_money_bal,
           alt_bill_date, alt_day_gap, unapproved_bill_no
      from classified
     where category = :category
     order by {order}
     limit :limit offset :offset
    """.format(order=order or _ITEM_DEFAULT_ORDER)
    rows = (await db.execute(text(sql), params)).mappings().all()
    count_sql = _BASE.format(where=where) + \
        " select count(*) as n from classified where category = :category"
    total = (await db.execute(text(count_sql), params)).scalar_one()
    return {"total": int(total), "items": [_item_out(r) for r in rows]}


def _item_out(r) -> dict:
    def s(v):
        return None if v is None else str(v)
    return {
        "id": str(r["id"]),
        "ap_invoice_number": r["ap_invoice_number"],
        "vendor_invoice_number": r["vendor_invoice_number"],
        "vendor_name": r["vendor_name"],
        "vendor_erp_id": r["erp_id"],
        "currency": r["currency"] or r["ccy"],
        "total_amount": s(r["total_amount"]),
        "paid_amount": s(r["paid_amount"]),
        "invoice_date": r["invoice_date"].isoformat() if r["invoice_date"] else None,
        "due_date": r["due_date"].isoformat() if r["due_date"] else None,
        "status": r["status"],
        "po_number": r["po_number"],
        "source": r["source"],
        "category": r["category"],
        "unapproved_bill_no": r["unapproved_bill_no"],
        "nc": {
            "bill_no": r["nc_bill_no"],
            # NC's own currency: money_cr and money_bal are in it, not in ours.
            "currency": r["nc_ccy"],
            "currency_differs": r["currency_differs"],
            "money_cr": s(r["nc_money_cr"]),
            "money_bal": s(r["nc_money_bal"]),
            "lines": r["nc_lines"],
            "supplier_agrees": r["supplier_agrees"],
            # NC billed minus what we recorded. Carried on every matched row,
            # not just in the dedicated panel, so a difference cannot be missed
            # by someone working the open list.
            "amount_gap": s(r["amount_gap"]),
            "amount_differs": r["currency_differs"] or (
                r["amount_gap"] is not None
                and abs(r["amount_gap"]) > float(AMOUNT_EPSILON)),
            # A negative NC line under our invoice number is a credit note, not
            # a smaller bill. Saying so stops it being read as an under-billing.
            "is_credit": r["nc_money_cr"] is not None and r["nc_money_cr"] < 0,
        } if r["nc_bill_no"] else None,
        # NC holds this number under another supplier. Not a match — shown so
        # somebody checks whether NC booked our invoice on the wrong supplier.
        "other_supplier": {
            "bill_no": r["other_bill_no"],
            "supplier_code": r["other_supplier_code"],
            "supplier_name": r["other_supplier_name"],
            "approved": r["other_approved"],
        } if r["other_bill_no"] else None,
        # Only present for invoice_no_mismatch: what NC appears to have keyed
        # instead. Shown so a human confirms before anyone edits NC.
        "nc_amount_match": {
            "bill_no": r["alt_bill_no"],
            "invoice_no": r["alt_invoice_no"],
            "money_cr": s(r["alt_money_cr"]),
            "money_bal": s(r["alt_money_bal"]),
            "bill_date": r["alt_bill_date"].isoformat() if r["alt_bill_date"] else None,
            # How far apart the two documents are dated. Small gap = almost
            # certainly the same invoice keyed wrong; near the limit = judge it.
            "day_gap": r["alt_day_gap"],
        } if r["alt_bill_no"] else None,
    }


async def date_anomalies(db: AsyncSession, f: ReconFilters) -> dict:
    """Judgement 6: invoice dates that cannot be right.

    A due date before the invoice date, or an invoice dated in the future, is
    almost always a day/month swap out of OCR. It matters because both feed the
    cash-flow buckets directly: a September invoice read as December moves real
    money into a month it will never be paid in.
    """
    where, params = f.clause()
    sql = f"""
    select i.id, i.ap_invoice_number, i.vendor_name, i.vendor_invoice_number,
           i.total_amount, i.currency, i.invoice_date, i.due_date, i.status,
           case when i.due_date < i.invoice_date then 'due_before_invoice'
                else 'invoice_in_future' end as reason
      from ap_invoices i
     where {where}
       and (i.due_date < i.invoice_date or i.invoice_date > cast(:plant_today as date))
     order by i.total_amount desc nulls last
    """
    # "In the future" = after today at the plant, not SQL current_date (UTC).
    params = {**params, "plant_today": plant_today()}
    rows = (await db.execute(text(sql), params)).mappings().all()
    return {"total": len(rows), "items": [{
        "id": str(r["id"]),
        "ap_invoice_number": r["ap_invoice_number"],
        "vendor_name": r["vendor_name"],
        "vendor_invoice_number": r["vendor_invoice_number"],
        "currency": r["currency"],
        "total_amount": str(r["total_amount"]) if r["total_amount"] is not None else None,
        "invoice_date": r["invoice_date"].isoformat() if r["invoice_date"] else None,
        "due_date": r["due_date"].isoformat() if r["due_date"] else None,
        "status": r["status"],
        "reason": r["reason"],
    } for r in rows]}


async def amount_mismatches(db: AsyncSession, f: ReconFilters) -> dict:
    """Judgement 7: our invoice matched NC, but for a different amount.

    The mirror image of `invoice_no_mismatch` — there the money agreed and the
    number did not; here the number agrees and the money does not. It is the
    more dangerous of the two, because an invoice in this state passes every
    other check on this page: it is matched, it is on NC's books, and the open
    list shows it as reconciled.

    Measured 2026-09-23 (dev1 mirror of production): 33 of 215 matched
    invoices, net 7,289.03. Two things the data says plainly:

    * **NC is higher in 31 of 33.** Not random keying noise — a direction. It is
      the same defect the invoice total check was built for: EPMS stores amount
      and tax, and derives the total, so freight, deposits and environmental
      fees printed on the invoice fall outside both fields and quietly vanish
      from our figure. Finance keys the paper total into NC, so NC keeps it.
      The gaps read like it: 19.00, 20.00, 25.00, 65.00, 90.00.
    * **Every one of them has a PO.** So the money that went missing is money
      against a purchase order, which is exactly the money a three-way match is
      supposed to protect.

    An invoice NC billed in another currency is a finding too, but it has no
    difference to show: it is listed and counted on its own, never subtracted.

    Drafts are excluded, the same way they are excluded everywhere else here: a
    draft can still be edited, so it is not yet a discrepancy. They are counted
    separately rather than dropped silently.
    """
    where, params = f.clause()
    sql = _BASE.format(where=where) + f"""
    select id, ap_invoice_number, vendor_invoice_number, vendor_name, erp_id,
           total_amount, invoice_date, status, po_number, source, category,
           nc_bill_no, nc_money_cr, nc_money_bal, nc_lines, amount_gap,
           currency, ccy, nc_ccy, currency_differs
      from classified
     where nc_bill_no is not null
       and (currency_differs or abs(amount_gap) > {AMOUNT_EPSILON})
       and status <> 'draft'
     order by abs(amount_gap) desc nulls first, id
    """
    rows = (await db.execute(text(sql), params)).mappings().all()
    drafts = (await db.execute(text(_BASE.format(where=where) + f"""
        select count(*) from classified
         where nc_bill_no is not null
           and (currency_differs or abs(amount_gap) > {AMOUNT_EPSILON})
           and status = 'draft'
    """), params)).scalar_one()

    # Totals over the whole finding, per direction and currency. One net figure
    # alone would let an over-billing cancel an under-billing and report neither.
    gaps = [(r["ccy"], r["amount_gap"]) for r in rows if not r["currency_differs"]]
    over = [(c, g) for c, g in gaps if g > 0]
    under = [(c, -g) for c, g in gaps if g < 0]
    return {
        "total": len(rows),
        "drafts_excluded": int(drafts),
        "nc_billed_more": {"invoices": len(over), "amounts": _amounts(_per_currency(over))},
        "nc_billed_less": {"invoices": len(under), "amounts": _amounts(_per_currency(under))},
        "different_currency": len(rows) - len(gaps),
        "items": [{
            "id": str(r["id"]),
            "ap_invoice_number": r["ap_invoice_number"],
            "vendor_invoice_number": r["vendor_invoice_number"],
            "vendor_name": r["vendor_name"],
            "vendor_erp_id": r["erp_id"],
            "currency": r["currency"] or r["ccy"],
            "nc_currency": r["nc_ccy"],
            "currency_differs": r["currency_differs"],
            "total_amount": str(r["total_amount"]) if r["total_amount"] is not None else None,
            "invoice_date": r["invoice_date"].isoformat() if r["invoice_date"] else None,
            "status": r["status"],
            "po_number": r["po_number"],
            "source": r["source"],
            "category": r["category"],
            "nc_bill_no": r["nc_bill_no"],
            "nc_money_cr": str(r["nc_money_cr"]),
            "nc_money_bal": str(r["nc_money_bal"]),
            "nc_lines": r["nc_lines"],
            "amount_gap": None if r["amount_gap"] is None else str(r["amount_gap"]),
            # NC's line is negative under our invoice number: a credit note, not
            # a smaller bill.
            "is_credit": r["nc_money_cr"] is not None and r["nc_money_cr"] < 0,
        } for r in rows],
    }
