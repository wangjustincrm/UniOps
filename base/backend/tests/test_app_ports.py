"""D5 (DIP review 2026-12-24): BaseApp sets the data filter's port on every build, so two apps built one after the
other never share a policy: the second, whose modules give none, runs unrestricted, not on the first's."""
from uniops_base import data_filter as df
from uniops_base.app import BaseApp, ModuleDef
from uniops_base.data_filter import UNRESTRICTED, Unrestricted

from tests.conftest import ASYNC_URL


class HideAll(Unrestricted):
    name = "hide_all"


async def _nobody():
    return None


async def _grants(*_args, **_kwargs):
    return False


def _app(name: str, policy=None) -> BaseApp:
    return BaseApp(name=name, database_url=ASYNC_URL, audit_model=object, actor=_nobody, grants=_grants, environ={},
                   modules=[ModuleDef(name=f"{name}_m", scope_policy=policy)])


def test_the_second_app_without_a_policy_does_not_inherit_the_first_s():
    first = HideAll()
    _app("one", first)
    assert df.scope_policy() is first  # the admission: a module's policy is installed
    _app("two")
    assert type(df.scope_policy()) is Unrestricted  # the denial: not the first app's
    assert df.scope_policy().grant(None) is UNRESTRICTED


def test_two_modules_giving_a_policy_are_still_refused():
    try:
        BaseApp(name="dup", database_url=ASYNC_URL, audit_model=object, actor=_nobody, grants=_grants, environ={},
                modules=[ModuleDef(name="a", scope_policy=HideAll()), ModuleDef(name="b", scope_policy=HideAll())])
    except ValueError as e:
        assert "app.scope_policy_duplicate" in str(e)
    else:
        raise AssertionError("two policies were accepted")


def test_the_references_are_the_modules_of_this_app_only():
    """Security review #7 (deletion.py): what points at a record comes from this app's modules, and a second app built
    without them does not keep the first's."""
    from uniops_base import deletion

    ref = deletion.Reference("thing", "things", object)
    BaseApp(name="refs", database_url=ASYNC_URL, audit_model=object, actor=_nobody, grants=_grants, environ={},
            modules=[ModuleDef(name="r", references=(ref,))])
    assert deletion.references() == (ref,)  # admit
    _app("none")
    assert deletion.references() == ()     # deny: not the first app's
