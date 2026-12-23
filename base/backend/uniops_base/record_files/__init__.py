"""A person's files on any record (docs/design/record-files.md): the table's columns (models.py), what may be attached
(types.py, from the bytes), and the declaration and its operations (service.py), served by `resource_router` under
`{path}/{id}/files` when a list's Resource declares `attachments=RecordFiles(model=...)`."""
from uniops_base.record_files.models import RecordFileMixin
from uniops_base.record_files.service import (FIELD, FORM_ALLOWANCE, Caps, FilesOf, RecordFiles, counted, scanner,
                                              size_words, use_scanner)
from uniops_base.record_files.types import DEFAULT_TYPES, TYPES, FileType, Refused, clean_name, detect

__all__ = ["DEFAULT_TYPES", "FIELD", "FORM_ALLOWANCE", "TYPES", "Caps", "FileType", "FilesOf", "RecordFileMixin",
           "RecordFiles", "Refused", "clean_name", "counted", "detect", "scanner", "size_words", "use_scanner"]
