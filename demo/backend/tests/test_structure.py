"""The demo is an application of the base: it imports the base, the base never imports it."""
import pathlib

import uniops_base

import demo_app
from demo_app.main import build


def test_the_base_never_names_the_demo():
    base = pathlib.Path(uniops_base.__file__).parent
    offenders = [p.name for p in base.rglob("*.py") if "demo_app" in p.read_text()]
    assert offenders == []
    here = pathlib.Path(demo_app.__file__).parent
    assert any("from uniops_base" in p.read_text() for p in here.rglob("*.py"))  # the rule's positive half


def test_without_the_dev_identity_switch_the_demo_does_not_start(monkeypatch):
    monkeypatch.delenv("DEMO_DEV_IDENTITY", raising=False)
    try:
        build("postgresql+asyncpg://x/y_test")
    except RuntimeError as e:
        assert "DEMO_DEV_IDENTITY" in str(e)
    else:
        raise AssertionError("started without DEMO_DEV_IDENTITY=1")
