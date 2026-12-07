"""L0 kernel unit tests (CORE_DESIGN §4.0)."""

from __future__ import annotations

import asyncio
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from pydantic import SecretStr

from platform_core.kernel import (Actor, ActorKind, Background, BusinessError, ConfigError, Conflict, Currency,
                                  ExecutionContext, Finding, FixedClock, Locale, MailConfig, Money, NeedsDecision,
                                  NotFound, Origin, PermissionDenied, PlatformConfig, PlatformError, Quantity,
                                  Registry, SecretRef, Severity, SystemClock, accept_correlation_id, bind_context,
                                  load_config, quantize, start_of_day, to_instant)


def ctx(actor: Actor | None = None) -> ExecutionContext:
    return ExecutionContext(actor=actor or Actor("u1", "U", ActorKind.USER), correlation_id="c1", causation_id=None,
                            clock=SystemClock("Europe/Berlin"), locale=Locale("en", "Europe/Berlin"),
                            origin=Origin.TEST)


# ── actor and context ───────────────────────────────────────────────────────────────────────────
def test_actor_kinds():
    assert {k.value for k in ActorKind} == {"user", "service", "system", "anonymous"}
    assert Actor.anonymous().id is None and not Actor.anonymous().roles
    assert not Actor.system().is_person
    with pytest.raises(ValueError):
        Actor(None, "x", ActorKind.ANONYMOUS, roles=frozenset({"admin"}))
    with pytest.raises(ValueError):
        Actor(None, "x", ActorKind.USER)


def test_context_is_set_and_reset_in_finally():
    with pytest.raises(PlatformError) as e:
        ExecutionContext.current()
    assert e.value.code == "context.missing"
    c = ctx()
    with pytest.raises(RuntimeError):
        with bind_context(c):
            assert ExecutionContext.current() is c
            raise RuntimeError
    assert ExecutionContext.current_or_none() is None


def test_context_derive_and_correlation_id():
    c = ctx()
    d = c.derive(origin=Origin.JOB, causation_id="m1")
    assert d.origin is Origin.JOB and d.causation_id == "m1" and d.actor is c.actor and c.origin is Origin.TEST
    assert accept_correlation_id("abc-1.2_3") == "abc-1.2_3"
    for bad in ("x" * 65, "a b", "<script>", None, ""):
        replaced = accept_correlation_id(bad)
        assert replaced != bad and len(replaced) == 32


# ── clock and time ──────────────────────────────────────────────────────────────────────────────
def test_clock_now_is_utc_and_today_in_business_zone():
    clock = FixedClock(datetime(2026, 1, 1, 3, 0, tzinfo=UTC), "America/Toronto")
    assert clock.now().tzinfo is UTC
    assert clock.today() == date(2025, 12, 31)  # 22:00 on Dec 31 in Toronto
    assert SystemClock("Asia/Shanghai").now().utcoffset().total_seconds() == 0


@pytest.mark.parametrize("zone", ["", "UTC+3", "+01:00", "Mars/Olympus", "GMT-5"])
def test_zones_are_validated(zone):
    with pytest.raises(BusinessError) as e:
        SystemClock(zone)
    assert e.value.code == "time.zone_invalid"
    with pytest.raises(BusinessError):
        Locale("en", zone)


def test_to_instant_gap():
    local = datetime(2026, 3, 29, 2, 30)  # Berlin springs forward 02:00 -> 03:00
    with pytest.raises(BusinessError) as e:
        to_instant(local, "Europe/Berlin")
    assert e.value.code == "time.nonexistent_local"
    shifted = to_instant(local, "Europe/Berlin", on_gap="shift_forward")
    assert shifted == datetime(2026, 3, 29, 1, 30, tzinfo=UTC)  # 03:30 CEST


def test_to_instant_fold():
    local = datetime(2026, 10, 25, 2, 30)  # Berlin falls back 03:00 -> 02:00: 02:30 happens twice
    assert to_instant(local, "Europe/Berlin") == datetime(2026, 10, 25, 0, 30, tzinfo=UTC)
    assert to_instant(local, "Europe/Berlin", on_fold="later") == datetime(2026, 10, 25, 1, 30, tzinfo=UTC)


def test_to_instant_plain_and_refusals():
    assert to_instant(datetime(2026, 7, 1, 12, 0), "America/Toronto") == datetime(2026, 7, 1, 16, 0, tzinfo=UTC)
    with pytest.raises(ValueError):
        to_instant(datetime(2026, 7, 1, tzinfo=UTC), "America/Toronto")


def test_start_of_day_on_dst_days():
    a = start_of_day(date(2026, 3, 8), "America/Toronto")  # 23-hour day
    b = start_of_day(date(2026, 3, 9), "America/Toronto")
    assert (b - a).total_seconds() == 23 * 3600
    c = start_of_day(date(2026, 11, 1), "America/Toronto")  # 25-hour day
    d = start_of_day(date(2026, 11, 2), "America/Toronto")
    assert (d - c).total_seconds() == 25 * 3600
    # a zone whose midnight falls in the gap (Santiago, 2026-09-06): shifted forward to 01:00 local
    s = start_of_day(date(2026, 9, 6), "America/Santiago")
    assert s.astimezone(UTC).hour == 4


# ── errors and findings ─────────────────────────────────────────────────────────────────────────
def test_error_family_statuses_and_params():
    assert (BusinessError("x").status, NotFound("x").status, PermissionDenied("x").status,
            Conflict("x").status, PlatformError("x").status) == (422, 404, 403, 409, 500)
    f = Finding("a.b", Severity.CONFIRM, {"n": 1})
    nd = NeedsDecision("needs", (f,))
    assert nd.status == 409 and nd.findings == (f,)
    with pytest.raises(TypeError):
        BusinessError("x", {"value": Decimal("1")})  # Decimal travels as str
    with pytest.raises(TypeError):
        BusinessError("x", {"obj": object()})


def test_finding_digest_is_canonical():
    a = Finding("dup.email", Severity.CONFIRM, {"a": 1, "b": "x"}, field="email")
    b = Finding("dup.email", Severity.WARN, {"b": "x", "a": 1})
    assert a.digest() == b.digest()  # code + canonical params only
    assert a.digest() != Finding("dup.email", Severity.CONFIRM, {"a": 2, "b": "x"}).digest()
    assert not Finding("x", Severity.BLOCK).overridable and a.overridable
    assert {s.value for s in Severity} == {"block", "reason_required", "confirm", "warn"}


# ── money ───────────────────────────────────────────────────────────────────────────────────────
def test_money_arithmetic_refuses_mixed_currencies_and_floats():
    a, b = Money(Decimal("10.50"), "CAD"), Money(Decimal("0.25"), "CAD")
    assert a + b == Money(Decimal("10.75"), "CAD") and a - b == Money(Decimal("10.25"), "CAD")
    assert a * 2 == Money(Decimal("21.00"), "CAD") and -a == Money(Decimal("-10.50"), "CAD") and b < a
    with pytest.raises(BusinessError) as e:
        a + Money(Decimal("1"), "USD")
    assert e.value.code == "money.currency_mismatch"
    with pytest.raises(BusinessError):
        a < Money(Decimal("1"), "USD")
    with pytest.raises(TypeError):
        Money(10.5, "CAD")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        a * 1.5
    with pytest.raises(TypeError):
        a * a


def test_quantity_refuses_mixed_units():
    q = Quantity(Decimal("2"), "kg")
    assert q + Quantity(Decimal("1.5"), "kg") == Quantity(Decimal("3.5"), "kg")
    with pytest.raises(BusinessError) as e:
        q + Quantity(Decimal("1"), "ea")
    assert e.value.code == "quantity.unit_mismatch"


def test_quantize_half_up_at_declared_points_only():
    cad, jpy, kwd = Currency("CAD", 2), Currency("JPY", 0), Currency("KWD", 3)
    assert quantize(Decimal("2.345"), "line", currency=cad) == Decimal("2.35")
    assert quantize(Decimal("-2.345"), "line", currency=cad) == Decimal("-2.35")
    assert quantize(Decimal("2.5"), "total", currency=jpy) == Decimal("3")
    assert quantize(Decimal("1.0005"), "total", currency=kwd) == Decimal("1.001")
    assert quantize(Decimal("0.123456789"), "qty", places=6) == Decimal("0.123457")
    with pytest.raises(ValueError):
        quantize(Decimal("1"), "", currency=cad)
    with pytest.raises(ValueError):
        quantize(Decimal("1"), "line")
    with pytest.raises(ValueError):
        Currency("cad", 2)


# ── registry ────────────────────────────────────────────────────────────────────────────────────
def test_registry_refuses_duplicates_and_freezes():
    r: Registry[str, int] = Registry("things")
    r.add("a", 1)
    with pytest.raises(PlatformError) as e:
        r.add("a", 2)
    assert e.value.code == "registry.duplicate"
    r.freeze()
    with pytest.raises(PlatformError) as e:
        r.add("b", 2)
    assert e.value.code == "registry.frozen"
    assert r["a"] == 1 and "a" in r and len(r) == 1 and list(r) == ["a"]


# ── config and secrets ──────────────────────────────────────────────────────────────────────────
def test_config_environment_required_no_default():
    with pytest.raises(ConfigError) as e:
        PlatformConfig.build(app_name="x", business_zone="America/Toronto")
    assert e.value.code == "config.environment_missing"
    with pytest.raises(ConfigError) as e:
        PlatformConfig.build(app_name="x", environment="staging", business_zone="America/Toronto")
    assert e.value.code == "config.environment_invalid"


def test_config_business_zone_required_and_validated():
    with pytest.raises(ConfigError) as e:
        PlatformConfig.build(app_name="x", environment="test")
    assert e.value.code == "config.business_zone_missing"
    with pytest.raises(ConfigError) as e:
        PlatformConfig.build(app_name="x", environment="test", business_zone="UTC+5")
    assert e.value.code == "config.business_zone_invalid"


def test_config_secrets_are_masked():
    secret = "hunter2-very-secret"
    cfg = PlatformConfig.build(app_name="x", environment="prod", business_zone="Europe/Berlin",
                               mail=MailConfig(host="smtp", password=SecretStr(secret)),
                               identity={"client_secret": secret, "issuer": "https://idp"})
    for shown in (repr(cfg), str(cfg), str(cfg.report()), repr(cfg.mail)):
        assert secret not in shown
    assert cfg.report()["mail"]["password"] == "***"
    assert cfg.report()["database"] == "SecretRef(PLATFORM_DATABASE_URL)"
    assert cfg.http.request_timeout.total_seconds() == 30 and cfg.auditing.partitions_ahead == 3
    with pytest.raises(Exception):
        cfg.environment = "dev"  # frozen


def test_load_config_from_env(monkeypatch):
    monkeypatch.setenv("PLATFORM_ENVIRONMENT", "test")
    monkeypatch.setenv("PLATFORM_BUSINESS_ZONE", "Asia/Shanghai")
    monkeypatch.setenv("PLATFORM_DATABASE", "OTHER_DB_URL")
    cfg = load_config(app_name="m0")
    assert (cfg.environment, cfg.business_zone, cfg.database.name) == ("test", "Asia/Shanghai", "OTHER_DB_URL")
    monkeypatch.delenv("PLATFORM_ENVIRONMENT")
    with pytest.raises(ConfigError) as e:
        load_config()
    assert e.value.code == "config.environment_missing"


def test_secret_ref_resolves_and_masks():
    ref = SecretRef("MY_TOKEN")
    value = ref.resolve({"MY_TOKEN": "s3cr3t"})
    assert value.get_secret_value() == "s3cr3t" and "s3cr3t" not in repr(value) and "s3cr3t" not in str(ref)
    with pytest.raises(ConfigError) as e:
        ref.resolve({})
    assert e.value.code == "config.secret_missing"
    assert SecretRef("X").resolve(store=lambda n: "from-store").get_secret_value() == "from-store"


# ── spawn and drain ─────────────────────────────────────────────────────────────────────────────
async def test_spawn_runs_in_fresh_context_with_explicit_ctx():
    import contextvars
    marker: contextvars.ContextVar[str] = contextvars.ContextVar("marker", default="none")
    marker.set("caller")
    bg = Background()
    job_ctx = ctx(Actor.system("jobs")).derive(origin=Origin.JOB)
    seen = {}

    async def work():
        seen["marker"] = marker.get()
        seen["actor"] = ExecutionContext.current().actor.name
        seen["origin"] = ExecutionContext.current().origin

    with bind_context(ctx()):
        task = bg.spawn(work(), name="t1", ctx=job_ctx)
    await task
    assert seen == {"marker": "none", "actor": "jobs", "origin": Origin.JOB}
    assert bg.pending == 0
    with pytest.raises(TypeError):
        bg.spawn(work(), name="t2", ctx=None)  # type: ignore[arg-type]


async def test_drain_waits_then_cancels_stragglers():
    bg = Background()
    done = []

    async def quick():
        await asyncio.sleep(0.01)
        done.append("quick")

    async def slow():
        await asyncio.sleep(30)

    bg.spawn(quick(), name="quick", ctx=ctx())
    bg.spawn(slow(), name="slow", ctx=ctx())
    cancelled = await bg.drain(timeout=0.5)
    assert done == ["quick"] and cancelled == 1 and bg.pending == 0
