"""python -m uniops_base.migrations <command> <package.module:CHAINS> [options]

  upgrade                    every chain in order: adopt or upgrade (runner.migrate)
  check                      each chain: no model change without a revision (alembic check)
  current                    each chain's revision in the database, and its head
  revision --chain N -m MSG  a new revision of chain N (--autogenerate: from the models), --rev-id ID (≤ 32 characters)
  downgrade --chain N REV    chain N down to REV (a revision refuses while it would lose rows)

The database URL is read from the environment variable --url-env (default DATABASE_URL), never from argv.
"""
from __future__ import annotations

import argparse
import importlib
import os
import sys

from alembic import command
from sqlalchemy import create_engine

from uniops_base.migrations import runner
from uniops_base.migrations.chain import Chain


def _chains(spec: str) -> list[Chain]:
    module, _, attr = spec.partition(":")
    chains = list(getattr(importlib.import_module(module), attr or "CHAINS"))
    assert all(isinstance(c, Chain) for c in chains), f"{spec} is not a list of Chain"
    return chains


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m uniops_base.migrations")
    p.add_argument("command", choices=("upgrade", "check", "current", "revision", "downgrade"))
    p.add_argument("chains", help="package.module:ATTRIBUTE, a list of Chain in run order")
    p.add_argument("target", nargs="?", help="downgrade: the revision")
    p.add_argument("--url-env", default="DATABASE_URL")
    p.add_argument("--chain")
    p.add_argument("-m", "--message")
    p.add_argument("--rev-id")
    p.add_argument("--autogenerate", action="store_true")
    a = p.parse_args(argv)
    chains = _chains(a.chains)
    url = os.environ.get(a.url_env)
    if not url:
        p.error(f"{a.url_env} is not set")
    if a.command == "upgrade":
        for o in runner.migrate(url, chains):
            print(f"{o.chain}: {o.action} ({o.before or '-'} -> {o.after})")
        return 0
    if a.command in ("revision", "downgrade"):
        named = [c for c in chains if c.name == a.chain]
        if not named:
            p.error(f"--chain is one of {', '.join(c.name for c in chains)}")
        chain = named[0]
        if a.command == "downgrade":
            if not a.target:
                p.error("downgrade needs the revision")
            runner.downgrade(url, chain, a.target)
            return 0
        if not a.message or (a.rev_id and len(a.rev_id) > 32):
            p.error("revision needs -m, and a --rev-id of at most 32 characters")
    engine = create_engine(runner.sync_url(url), future=True)
    try:
        with engine.connect() as c:
            for chain in chains:
                if a.command == "revision" and chain.name != a.chain:
                    continue
                cfg = runner.config(chain, c)
                if a.command == "check":
                    command.check(cfg)
                    print(f"{chain.name}: no change")
                elif a.command == "current":
                    print(f"{chain.name}: {runner._current(c, chain) or '-'} (head {runner.head(chain)})")
                else:
                    command.revision(cfg, message=a.message, autogenerate=a.autogenerate, rev_id=a.rev_id)
                c.commit()
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main())
