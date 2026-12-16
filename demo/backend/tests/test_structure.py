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


def test_neither_sign_in_said_the_demo_does_not_start_and_either_one_does(monkeypatch):
    monkeypatch.delenv("DEMO_DEV_IDENTITY", raising=False)
    monkeypatch.delenv("DEMO_SIGN_IN", raising=False)
    url = "postgresql+asyncpg://x/y_test"
    try:
        build(url)
    except RuntimeError as e:
        assert "DEMO_SIGN_IN=oidc" in str(e)  # deny
    else:
        raise AssertionError("started with no sign-in")
    oidc = {"DEMO_SIGN_IN": "oidc", "DEMO_OIDC_ISSUER": "https://idp.test/dex", "DEMO_OIDC_CLIENT_ID": "c",
            "DEMO_OIDC_CLIENT_SECRET": "s", "DEMO_BASE_URL": "https://demo.test"}
    assert build(url, oidc).sign_in is not None  # admit: through the provider, with /auth/* mounted
    assert build(url, {"DEMO_DEV_IDENTITY": "1"}).sign_in is None  # admit: the dev header (tests, until slice 3)


def test_the_server_keeps_no_access_log():
    """uvicorn's access line would carry /auth/callback?code=&state= (P1.3 slice 1, limit 2)."""
    serve = (pathlib.Path(__file__).parents[1] / "scripts" / "in_container.sh").read_text()
    line = next(x for x in serve.splitlines() if "uvicorn demo_app.main:create_app" in x)
    assert "--no-access-log" in line
