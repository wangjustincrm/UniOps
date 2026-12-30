"""Calculation batch 3, MRP (PRD draft AST-065, decided by Cassie 2026-12-02).

The MRP fields themselves (available as the Inventory page counts it, days to
expiry, days in stock, extra over the net need, days to the order date, plan
against forecast) are worked out and tested in mrp-api. Here: what the Assistant
says from them — how long the stock lasts by the current MRP plan, what has to be
ordered now, and stock by age — with a port that answers fixed rows.
"""
from datetime import date, timedelta

from app.core.plant_time import plant_today
from app.services import answer_facts


class _Port:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    async def query(self, request):
        self.asked.append(request)
        for match, rows in self.answers:
            if match(request):
                return {"rows": rows}
        return {"rows": []}


def _entity(name, *, metric=None):
    return lambda q: q["entity"] == name and (metric is None or metric in (q.get("metrics") or []))


async def test_stock_lasts_to_the_first_short_week():
    week = (plant_today() + timedelta(days=21)).isoformat()
    port = _Port([(_entity("wms_inventory_lot", metric="available"), [{"uom": "KG", "available": "5000"}]),
                  (_entity("mrp_purchase_suggestion"), [{"need_week": week, "net_qty": "300", "gross_qty": "1800"}])])
    result = {"entity": "wms_inventory_lot", "rows": []}
    query = {"entity": "wms_inventory_lot", "where": [{"field": "material_code", "op": "eq", "value": "M-1"}]}
    await answer_facts._stock_cover(port, "M-1 的库存还能用几周？", query, result)
    zh = result["said_with_this_list"][0][2]
    assert "M-1：可用 5000 KG（和 Inventory 页面的算法一样）" in zh
    assert "那一周开始缺 300（那周计划需求 1800）" in zh and "按 MRP 计划算的" in zh
    shortage = [q for q in port.asked if q["entity"] == "mrp_purchase_suggestion"][0]
    assert {"field": "net_qty", "op": "gt", "value": 0} in shortage["where"]


async def test_no_short_week_means_the_whole_plan_is_covered():
    port = _Port([(_entity("wms_inventory_lot", metric="available"), [{"uom": "KG", "available": "50"}])])
    result = {"entity": "mrp_purchase_suggestion", "rows": []}
    query = {"entity": "mrp_purchase_suggestion", "where": [{"field": "material_code", "op": "eq", "value": "M-2"}]}
    await answer_facts._stock_cover(port, "M-2 够用到什么时候", query, result)
    assert "目前的 MRP 计划里没有哪一周会缺" in result["said_with_this_list"][0][2]


async def test_what_to_order_now():
    today = plant_today()
    rows = [{"material_code": "M-1", "partner_code": "S1", "need_week": today.isoformat(),
             "order_date": (today - timedelta(days=2)).isoformat(), "days_to_order_date": -2, "suggested_qty": "500"},
            {"material_code": "M-3", "partner_code": None, "need_week": today.isoformat(),
             "order_date": today.isoformat(), "days_to_order_date": 0, "suggested_qty": "12.5"}]
    port = _Port([(_entity("mrp_purchase_suggestion"), rows)])
    result = {"entity": "mrp_purchase_suggestion", "rows": []}
    await answer_facts._order_now(port, "哪些采购建议该下单了？", {"entity": "mrp_purchase_suggestion"}, result)
    zh = result["said_with_this_list"][0][2]
    assert zh.startswith("已过下单日期 1 条，7 天内要下单 1 条。")
    assert "M-1（S1）" in zh and "已过下单日期 2 天，建议量 500" in zh
    assert "M-3（无供应商）" in zh and "今天，建议量 12.5" in zh


async def test_stock_by_age():
    def bucket(lo):
        return lambda q: q["entity"] == "wms_inventory_lot" and {"field": "days_in_stock", "op": "gte", "value": lo} in q["where"]
    port = _Port([(bucket(0), [{"uom": "KG", "count": 2, "qty": "100"}]),
                  (bucket(181), [{"uom": "KG", "count": 1, "qty": "7.5"}])])
    result = {"entity": "wms_inventory_lot", "rows": []}
    await answer_facts._stock_age(port, "库龄分布怎么样？", {"entity": "wms_inventory_lot"}, result)
    zh = result["said_with_this_list"][0][2]
    assert "KG：0–30 天 2 批，100；31–90 天 0 批，0；91–180 天 0 批，0；180+ 天 1 批，7.5。" in zh


class _Refusing:
    """The built-in Assistant's copy of mrp.yaml has no computed MRP fields (they are
    mrp-api's), and a caller may not see the data: neither is "nothing short"."""
    def __init__(self, how):
        self.how = how

    async def query(self, request):
        from app.services import assistant_port
        if self.how == "rejected":
            raise assistant_port.QueryRejected("Unknown metric 'available' on wms_inventory_lot.")
        return {"rows": [], "denied": True}


async def test_unreadable_mrp_data_says_nothing_rather_than_nothing_short():
    query = {"entity": "wms_inventory_lot", "where": [{"field": "material_code", "op": "eq", "value": "M-1"}]}
    for how in ("rejected", "denied"):
        for fn, question in ((answer_facts._stock_cover, "M-1 的库存还能用几周？"),
                             (answer_facts._order_now, "哪些物料现在要下单？"),
                             (answer_facts._stock_age, "库龄超过 90 天的有多少？")):
            result = {"entity": "wms_inventory_lot", "rows": []}
            await fn(_Refusing(how), question, query, result)
            assert not result.get("said_with_this_list"), (how, fn.__name__, result)
