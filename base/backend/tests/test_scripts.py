"""The one-off scripts' shared entry (uniops_base/scripts.py, phase 2 gap 14): a dry run unless --apply, one JSON
line, a failure's type only, and no SQL or parameter from the engine it runs through."""
import json
import logging

from sqlalchemy.ext.asyncio import create_async_engine

from uniops_base.scripts import ScriptArgs, script_main


def test_a_dry_run_unless_apply_and_flags_values_positionals():
    a = ScriptArgs(("2026-11-04", "--record", "5", "--relink"), takes_values=("record",))
    assert (a.apply, a.flag("relink"), a.value("record"), a.positional) == (False, True, "5", ["2026-11-04"])
    assert ScriptArgs(("--apply",)).apply  # admit
    assert not ScriptArgs(("--applied", "apply")).apply  # deny: only the flag itself
    # a flag not declared as taking a value does not swallow the next word
    assert ScriptArgs(("--relink", "x")).positional == ["x"]


def test_prints_the_result_with_apply_as_one_json_line(capsys):
    async def run(a):
        return {"records": 2}
    assert script_main(run, argv=["--apply"]) == 0
    assert json.loads(capsys.readouterr().out) == {"apply": True, "records": 2}


def test_a_failure_prints_only_its_type_never_its_text(capsys):
    async def run(a):
        raise ValueError("contact Jane Doe, 1 Main St")
    assert script_main(run, argv=[]) == 1
    out = capsys.readouterr().out
    assert json.loads(out) == {"apply": False, "error": "ValueError"} and "Jane" not in out


def test_the_engine_echoes_nothing_and_hides_parameters(capsys):
    engine = create_async_engine("postgresql+asyncpg://u@localhost/x", echo=True)
    logging.getLogger("sqlalchemy.engine").setLevel(logging.INFO)
    assert engine.sync_engine.echo and not engine.sync_engine.hide_parameters  # as configured

    async def run(a):
        return {}
    assert script_main(run, engine=engine, argv=[]) == 0
    assert not engine.sync_engine.echo and engine.sync_engine.hide_parameters
    assert logging.getLogger("sqlalchemy.engine").level == logging.WARNING
    capsys.readouterr()
