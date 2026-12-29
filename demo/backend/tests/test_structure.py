"""The demo is an application of the base: it imports the base, the base never imports it."""
import pathlib

from joserfc.jwk import RSAKey

import uniops_base
from uniops_base.identity.provider import SigningKeyError

import demo_app
from demo_app.main import build


def test_the_base_never_names_the_demo():
    base = pathlib.Path(uniops_base.__file__).parent
    offenders = [p.name for p in base.rglob("*.py") if "demo_app" in p.read_text()]
    assert offenders == []
    here = pathlib.Path(demo_app.__file__).parent
    assert any("from uniops_base" in p.read_text() for p in here.rglob("*.py"))  # the rule's positive half


def test_neither_sign_in_said_the_demo_does_not_start_and_either_one_does(monkeypatch, tmp_path):
    monkeypatch.delenv("DEMO_DEV_IDENTITY", raising=False)
    monkeypatch.delenv("DEMO_SIGN_IN", raising=False)
    url = "postgresql+asyncpg://x/y_test"
    try:
        build(url)
    except RuntimeError as e:
        assert "DEMO_SIGN_IN=oidc" in str(e)  # deny
    else:
        raise AssertionError("started with no sign-in")
    key = tmp_path / "idp.pem"
    key.write_bytes(RSAKey.generate_key(2048).as_pem(private=True))
    key.chmod(0o644)
    oidc = {"DEMO_SIGN_IN": "oidc", "DEMO_OIDC_CLIENT_SECRET": "s", "DEMO_BASE_URL": "https://demo.test",
            "DEMO_IDP_KEY_FILE": str(key)}
    try:
        build(url, oidc)
    except SigningKeyError as e:
        assert "chmod 600" in str(e)  # deny: a key file others can read
    else:
        raise AssertionError("started with a key file others can read")
    key.chmod(0o600)
    app = build(url, oidc)
    assert app.sign_in is not None and app.provider is not None  # admit: through its own provider
    assert app.provider.settings.issuer == "https://demo.test/idp"
    assert build(url, {"DEMO_DEV_IDENTITY": "1"}).sign_in is None  # admit: the dev header (the tests')


def test_the_server_keeps_no_access_log():
    """uvicorn's access line would carry /auth/callback?code=&state= (P1.3 slice 1, limit 2)."""
    serve = (pathlib.Path(__file__).parents[1] / "scripts" / "in_container.sh").read_text()
    line = next(x for x in serve.splitlines() if "uvicorn demo_app.main:create_app" in x)
    assert "--no-access-log" in line


def test_the_api_description_is_on_only_where_the_server_says_so():
    url = "postgresql+asyncpg://u:p@localhost/x_test"  # never connected
    assert build(url, {"DEMO_DEV_IDENTITY": "1"}).api_docs is False  # deny: off by default
    assert build(url, {"DEMO_DEV_IDENTITY": "1", "DEMO_API_DOCS": "1"}).api_docs is True  # admit: DEMO_API_DOCS=1


def test_the_seed_makes_the_roles_the_app_declares_and_lists_none_of_its_own():
    import inspect
    from demo_app import seed
    from demo_app.roles import STARTING_ROLES
    app = build("postgresql+asyncpg://u:p@localhost/x_test", {"DEMO_DEV_IDENTITY": "1"})
    assert set(app.starting_roles) == {r.key for r in STARTING_ROLES}  # the app reads roles.py
    assert "app.starting_roles" in inspect.getsource(seed.seed_identity)  # the seed reads the app's declaration
    assert not hasattr(seed, "ROLES") and not hasattr(seed, "ADMIN_KEYS")  # and keeps no list of its own to drift


def test_the_demo_says_what_a_move_never_gives_its_administrator():
    """The demo's Administrator holds identity.provider.rotate: the demo declares its own list (Login-as only), so the
    move's starting-set check does not refuse it for rotate. The roles' keys themselves are as before."""
    from uniops_base.identity import move_from_uniops as move
    from demo_app.roles import ADMIN_KEYS
    app = build("postgresql+asyncpg://u:p@localhost/x_test", {"DEMO_DEV_IDENTITY": "1"})
    assert app.starting_roles["admin"].keys == ADMIN_KEYS and move.PROVIDER_ROTATE in ADMIN_KEYS
    assert move.left_out(app) == {"identity.users.impersonate"}
    keys, problems = move.admin_keys(app, ("contacts.",))
    assert move.PROVIDER_ROTATE in keys and "identity.users.impersonate" not in keys
    assert problems == []
