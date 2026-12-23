"""The file register in the demo (phase 2 gap 7, docs/design/file-register.md §8): the base's files, links and run
log tables on the demo's base, filled by the partner connection's run over the in-memory fake (demo_app/connections.py).

What a file means here: a CSV whose first line is `contact,note` is the demo's "Contact notes"; each row's contact id
links the file to that contact, and the file is then PROCESSED. Anything else is not ours (left on the fake). A file
over DEMO_FILES_MAX_BYTES (default 20 MB) is never downloaded. Moving a file after reading is always refused (writing
is off in the demo): the run log says "would have written"."""
from __future__ import annotations

import os

from sqlalchemy import select

from uniops_base.file_register import (
    FILES_READ, FILES_RETRY, IN_FILE, PROCESSED, Classified, FileLinkMixin, FileRecordMixin, FileRegister, RunLogMixin,
    link, unreadable_task_kind,
)
from uniops_base.records import Record

from demo_app.db import DemoBase

HEADER = "contact,note"
NOTES = "Contact notes"


class StoredFile(Record, FileRecordMixin, DemoBase, record_type="files.file", label="File", read=FILES_READ,
                 write=FILES_RETRY, title="remote_name"):
    __tablename__ = "demo_files"


class FileLink(FileLinkMixin, DemoBase):
    __tablename__ = "demo_file_links"
    files_table = "demo_files"


class LogEntry(RunLogMixin, DemoBase):
    __tablename__ = "demo_run_log"
    files_table = "demo_files"


def classify(data: bytes, name: str) -> Classified:  # noqa: ARG001
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return Classified("Binary", ours=False)
    lines = text.splitlines()
    if not lines or lines[0].strip() != HEADER:
        return Classified("Other", ours=False)
    bad = [n for n, line in enumerate(lines[1:], start=2) if line.strip() and not line.split(",")[0].strip().isdigit()]
    if bad:
        return Classified(NOTES, readable=False, problem=f"line {bad[0]} has no contact number")
    return Classified(NOTES)


async def process(uow, f, data: bytes, c: Classified) -> None:  # noqa: ARG001
    """Each row's contact (when it exists) linked once; then the file is PROCESSED."""
    from demo_app.contacts.models import Contact
    ids = {int(line.split(",")[0]) for line in data.decode("utf-8").splitlines()[1:] if line.strip()}
    found = (await uow.session.execute(select(Contact.id).where(Contact.id.in_(ids)))).scalars() if ids else []
    for cid in found:
        await link(uow.session, FileLink, f.id, "contacts.contact", cid)
    IN_FILE.transition(f, PROCESSED, actor=uow.actor, events=uow.events)


REGISTER = FileRegister(file_model=StoredFile, link_model=FileLink, log_model=LogEntry, classify=classify,
                        environ=os.environ, prefix="DEMO", process=process,
                        unreadable_kind=unreadable_task_kind(StoredFile, "files_clerk"))
