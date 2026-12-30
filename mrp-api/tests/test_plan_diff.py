"""版本差异：这一版和上一版差在哪。

计划员每月对着 79 列的矩阵重新核一遍是不现实的 —— 「延续而非替换」的本质
诉求是**一眼看出这次和上次差在哪**。差异按**矩阵格子**（产品 × 计划周）算，
和屏幕上看到的粒度一致；换成需求月粒度，标记就落不到格子上。
"""
from datetime import date
from decimal import Decimal

import pytest

from app.api.v1 import mps as mps_module
from app.api.v1.mps import diff_cells
from tests.test_mps_api import (
    _confirmed_version, _factory_rule, _future_month, _no_shelf_life,
)


class _Line:
    """MrpMpsLine 的最小替身 —— `diff_cells` 是纯函数，不该为了测它建库。"""

    def __init__(self, code, week, qty, *, gap=False):
        self.material_code = code
        self.plan_week_start = week
        self.qty = Decimal(qty)
        self.capacity_gap = gap


W1, W2 = date(2026, 9, 5), date(2026, 9, 12)


def test_an_unchanged_plan_has_no_cells():
    lines = [_Line("A", W1, "30"), _Line("B", W2, "20")]
    cells, summary = diff_cells(lines, [_Line("A", W1, "30"), _Line("B", W2, "20")])
    assert cells == []
    assert summary == {"products_changed": 0, "weeks_changed": 0, "total_delta": Decimal("0")}


def test_an_increase_and_a_decrease_are_both_reported():
    cells, summary = diff_cells(
        [_Line("A", W1, "50"), _Line("B", W2, "10")],
        [_Line("A", W1, "30"), _Line("B", W2, "20")],
    )
    assert [(c["material_code"], c["plan_week_start"], c["before"], c["after"], c["delta"])
            for c in cells] == [
        ("A", W1, Decimal("30"), Decimal("50"), Decimal("20")),
        ("B", W2, Decimal("20"), Decimal("10"), Decimal("-10")),
    ]
    assert summary["products_changed"] == 2
    assert summary["weeks_changed"] == 2
    assert summary["total_delta"] == Decimal("10")


def test_a_cell_that_only_exists_now_reads_as_from_zero():
    cells, _ = diff_cells([_Line("A", W1, "40")], [])
    assert cells[0]["before"] == Decimal("0")
    assert cells[0]["after"] == Decimal("40")


def test_a_cell_that_has_vanished_is_still_reported():
    """★这一版没有的格子在矩阵里根本没有行 —— 而「某个品被整个挪走了」正是
    最该被看见的变化。漏掉它，差异视图就只剩一半。"""
    cells, summary = diff_cells([], [_Line("A", W1, "40")])
    assert cells[0]["before"] == Decimal("40")
    assert cells[0]["after"] == Decimal("0")
    assert cells[0]["delta"] == Decimal("-40")
    assert summary["total_delta"] == Decimal("-40")


def test_capacity_gap_lines_are_not_production_and_never_diffed():
    """缺口是未满足的需求，不是产量。把它算进差异，一个从未生产过的量会
    显示成「减少」。"""
    cells, _ = diff_cells([_Line("A", W1, "30")],
                          [_Line("A", W1, "30"), _Line("A", W1, "999", gap=True)])
    assert cells == []


def test_several_lines_on_one_cell_are_summed_before_comparing():
    """一条摊平的生产线在同一周可能有多行（不同需求月）。"""
    cells, _ = diff_cells([_Line("A", W1, "20"), _Line("A", W1, "10")],
                          [_Line("A", W1, "30")])
    assert cells == []


def test_cells_are_ordered_by_product_then_week():
    cells, _ = diff_cells(
        [_Line("B", W1, "5"), _Line("A", W2, "5"), _Line("A", W1, "5")], [])
    assert [(c["material_code"], c["plan_week_start"]) for c in cells] == [
        ("A", W1), ("A", W2), ("B", W1)]


# ── 端点 ─────────────────────────────────────────────────────────────────


async def _run_for(client, db_session, headers, *, start, qty="100"):
    version, _ = await _confirmed_version(db_session, start=start, months=2,
                                          monthly_qty=qty)
    r = await client.post(
        "/api/v1/mps/runs",
        json={"forecast_version_id": version["id"], "production_lead_weeks": 0},
        headers=headers,
    )
    assert r.status_code == 201, r.text
    return r.json()


@pytest.mark.anyio
async def test_with_no_plan_in_force_the_baseline_falls_back_to_the_previous_version(
    client, db_session, admin_token, monkeypatch,
):
    """两版都还是草稿、没有生效版 —— 此时「上一版」是唯一说得通的基准。"""
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)

    v1 = await _run_for(client, db_session, headers, start=month, qty="100")
    v2 = await _run_for(client, db_session, headers, start=month, qty="150")

    r = await client.get(f"/api/v1/mps/runs/{v2['id']}/diff", headers=headers)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["baseline_run_id"] == v1["id"]
    assert body["cells"], "the two versions differ, so the diff must not be empty"
    assert Decimal(body["summary"]["total_delta"]) > 0     # 150 > 100


@pytest.mark.anyio
async def test_the_first_version_has_no_baseline_and_that_is_not_an_error(
    client, db_session, admin_token, monkeypatch,
):
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)

    only = await _run_for(client, db_session, headers, start=_future_month(1))
    r = await client.get(f"/api/v1/mps/runs/{only['id']}/diff", headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["baseline_run_id"] is None
    assert r.json()["cells"] == []


@pytest.mark.anyio
async def test_diff_accepts_an_explicit_baseline(
    client, db_session, admin_token, monkeypatch,
):
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)

    v1 = await _run_for(client, db_session, headers, start=month, qty="100")
    v2 = await _run_for(client, db_session, headers, start=month, qty="150")
    v3 = await _run_for(client, db_session, headers, start=month, qty="200")

    r = await client.get(f"/api/v1/mps/runs/{v3['id']}/diff?against={v1['id']}",
                         headers=headers)
    assert r.status_code == 200, r.text
    assert r.json()["baseline_run_id"] == v1["id"]
    assert r.json()["baseline_run_no"] == v1["run_no"]
    # 默认基准会是 v2；显式指定必须真的换掉基准
    default_body = (await client.get(f"/api/v1/mps/runs/{v3['id']}/diff",
                                     headers=headers)).json()
    assert default_body["baseline_run_id"] == v2["id"]
    assert default_body["summary"] != r.json()["summary"]


@pytest.mark.anyio
async def test_an_unknown_baseline_is_404(client, db_session, admin_token, monkeypatch):
    import uuid as _uuid

    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    run = await _run_for(client, db_session, headers, start=_future_month(1))

    r = await client.get(f"/api/v1/mps/runs/{run['id']}/diff?against={_uuid.uuid4()}",
                         headers=headers)
    assert r.status_code == 404, r.text


# ── 基准 = 当前生效版（用户 2026-08-17 拍板改的）────────────────────────
#
# 原来的默认是「同组上一版」，被这个问题问倒了：两版、新的那版是 Active ——
# 选旧那版，它根本没有上一版；选 Active 那版，上一版又是另一版。
# 「上一版」的含义随站在哪一行而变，最老那行还没有答案。改成跟生效版比，
# 每一行的答案都一样清楚。


@pytest.mark.anyio
async def test_diff_compares_against_the_plan_in_force(
    client, db_session, admin_token, monkeypatch,
):
    """选一个非生效的已发布版 → 基准是 Active 那版，且明确标出 kind。"""
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)

    older = await _run_for(client, db_session, headers, start=month, qty="100")
    newer = await _run_for(client, db_session, headers, start=month, qty="150")
    # 两版都发布，后发布的成为 Active
    await client.post(f"/api/v1/mps/runs/{older['id']}/confirm-release", headers=headers)
    await client.post(f"/api/v1/mps/runs/{newer['id']}/confirm-release", headers=headers)

    body = (await client.get(f"/api/v1/mps/runs/{older['id']}/diff",
                             headers=headers)).json()
    assert body["baseline_run_id"] == newer["id"]      # ← Active，不是「上一版」
    assert body["baseline_kind"] == "active"


@pytest.mark.anyio
async def test_the_active_plan_is_compared_against_the_one_it_replaced(
    client, db_session, admin_token, monkeypatch,
):
    """★打开的就是生效版时不能没有答案 —— 跟它取代的那一版比。"""
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)

    older = await _run_for(client, db_session, headers, start=month, qty="100")
    newer = await _run_for(client, db_session, headers, start=month, qty="150")
    await client.post(f"/api/v1/mps/runs/{older['id']}/confirm-release", headers=headers)
    await client.post(f"/api/v1/mps/runs/{newer['id']}/confirm-release", headers=headers)

    body = (await client.get(f"/api/v1/mps/runs/{newer['id']}/diff",
                             headers=headers)).json()
    assert body["baseline_run_id"] == older["id"]
    assert body["baseline_kind"] == "previous"


@pytest.mark.anyio
async def test_the_only_plan_in_force_has_nothing_to_compare_against(
    client, db_session, admin_token, monkeypatch,
):
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    only = await _run_for(client, db_session, headers, start=_future_month(1))
    await client.post(f"/api/v1/mps/runs/{only['id']}/confirm-release", headers=headers)

    body = (await client.get(f"/api/v1/mps/runs/{only['id']}/diff",
                             headers=headers)).json()
    assert body["baseline_run_id"] is None
    assert body["baseline_kind"] is None
    assert body["cells"] == []


@pytest.mark.anyio
async def test_an_explicit_baseline_is_reported_as_such(
    client, db_session, admin_token, monkeypatch,
):
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)
    a = await _run_for(client, db_session, headers, start=month, qty="100")
    b = await _run_for(client, db_session, headers, start=month, qty="150")

    body = (await client.get(f"/api/v1/mps/runs/{b['id']}/diff?against={a['id']}",
                             headers=headers)).json()
    assert body["baseline_run_id"] == a["id"]
    assert body["baseline_kind"] == "explicit"


# ── The version the active plan replaced (ISS-0396, FR-PLN-09) ────────────


async def _release(client, headers, run):
    r = await client.post(f"/api/v1/mps/runs/{run['id']}/confirm-release", headers=headers)
    assert r.status_code == 200, r.text


async def _baseline(client, headers, run):
    body = (await client.get(f"/api/v1/mps/runs/{run['id']}/diff", headers=headers)).json()
    return body["baseline_run_id"], body["baseline_kind"]


@pytest.mark.anyio
async def test_a_draft_made_in_between_is_not_the_version_that_was_replaced(
    client, db_session, admin_token, monkeypatch,
):
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)
    v1 = await _run_for(client, db_session, headers, start=month, qty="100")
    await _release(client, headers, v1)
    await _run_for(client, db_session, headers, start=month, qty="777")     # never released
    v3 = await _run_for(client, db_session, headers, start=month, qty="150")
    await _release(client, headers, v3)
    assert await _baseline(client, headers, v3) == (v1["id"], "previous")


@pytest.mark.anyio
async def test_the_first_plan_in_force_replaced_nothing_even_when_a_draft_is_older(
    client, db_session, admin_token, monkeypatch,
):
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)
    await _run_for(client, db_session, headers, start=month, qty="777")
    first = await _run_for(client, db_session, headers, start=month, qty="100")
    await _release(client, headers, first)
    assert await _baseline(client, headers, first) == (None, None)


@pytest.mark.anyio
async def test_after_switching_back_the_replaced_version_is_the_one_switched_from(
    client, db_session, admin_token, monkeypatch,
):
    """Also into the next month's plans, where every older run is superseded at
    the same moment: v1 was in force then, although v2 was released later."""
    monkeypatch.setattr(mps_module, "resolve_shelf_life", _no_shelf_life)
    headers = {"Authorization": f"Bearer {admin_token}"}
    await _factory_rule(client, headers)
    month = _future_month(1)
    v1 = await _run_for(client, db_session, headers, start=month, qty="100")
    v2 = await _run_for(client, db_session, headers, start=month, qty="150")
    await _release(client, headers, v1)
    await _release(client, headers, v2)
    back = await client.post(f"/api/v1/mps/runs/{v1['id']}/set-default", headers=headers)
    assert back.status_code == 200, back.text
    assert await _baseline(client, headers, v1) == (v2["id"], "previous")

    following = await _run_for(client, db_session, headers, start=_future_month(2), qty="120")
    await _release(client, headers, following)
    assert await _baseline(client, headers, following) == (v1["id"], "previous")
