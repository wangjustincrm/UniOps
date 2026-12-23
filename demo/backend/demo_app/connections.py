"""Connections (phase-2 gaps 5–6, docs/design/connections.md §8): the base's connection, run and settings tables on
the demo's base, and the SFTP kind on the IN-MEMORY FAKE only. The demo builds no real gateway (no AsyncsshSftp, no
asyncssh): whatever a person types, nothing reaches outside (tests/test_connections.py proves it).

What is reached at all is still the server's: DEMO_SFTP_ALLOWED_HOSTS (fail closed; dev.sh and scripts/test.sh set
the fake's own host, fake.sftp.invalid). Writes are refused by the guard (DEMO_SFTP_WRITES unset, DEMO_SFTP_WRITE_HOSTS
empty). The partner's secret is DEMO_SECRET_CONN_PARTNER, a throwaway value dev.sh makes; the carrier's is never set.
DEMO_CONNECTIONS_LOOP=0 turns the scheduler's loop off (the tests tick it themselves)."""
from __future__ import annotations

import os

from uniops_base.connections import CONNECTIONS_MANAGE, CONNECTIONS_READ, ConnectionMixin, SftpFields, \
    connections_module, sftp_kind
from uniops_base.entities import Audited
from uniops_base.jobs import RunRecordMixin
from uniops_base.records import Record
from uniops_base.settings_registry import SettingRecordMixin
from uniops_base.sftp import FakeSftp

from demo_app.db import DemoBase
from demo_app.files import REGISTER

FAKE_HOST = "fake.sftp.invalid"  # .invalid: a name no DNS answers (RFC 2606)
READ_FOLDER = "/out/partner"


class Connection(Record, ConnectionMixin, SftpFields, DemoBase, record_type="connections.connection",
                 label="Connection", read=CONNECTIONS_READ, write=CONNECTIONS_MANAGE, title="name"):
    __tablename__ = "demo_connections"


class JobRun(RunRecordMixin, DemoBase):
    """Every scheduled job's runs (Q4: the run log of gap 7 builds on it)."""
    __tablename__ = "demo_job_runs"


class DemoSetting(SettingRecordMixin, Audited, DemoBase):
    """The demo's runtime settings (settings_registry.py): today only "automatic runs paused"."""
    __tablename__ = "demo_settings"


def sample_files() -> dict[str, bytes]:
    """The partner's folder: two contact-notes files, a copy of the first (a duplicate) and one that is not ours."""
    first = b"contact,note\n1,Called back\n2,Sent the price list\n"
    return {f"{READ_FOLDER}/notes-1.csv": first, f"{READ_FOLDER}/notes-2.csv": b"contact,note\n3,Asked for a visit\n",
            f"{READ_FOLDER}/notes-copy.csv": first, f"{READ_FOLDER}/readme.txt": b"The partner's folder.\n"}


# The only gateway the demo has: in memory, reset on every restart
GATEWAY = FakeSftp(sample_files())
# Its runs read the folder into the file register (demo_app/files.py)
SFTP = sftp_kind(gateway=GATEWAY, environ=os.environ, prefix="DEMO", run=REGISTER.intake)
MODULE = connections_module(connection_model=Connection, run_model=JobRun, settings_model=DemoSetting, kinds=(SFTP,),
                            prefix="DEMO", environ=os.environ, latch_role="connections_manager",
                            loop_seconds=None if os.environ.get("DEMO_CONNECTIONS_LOOP") == "0" else 30.0)
