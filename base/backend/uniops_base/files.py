"""A file over HTTP, one way: answered (FileResult) or sent by a person (read_upload). Answered (user 2026-11-24): its name is data (a customer's PO number, a partner's file) and
may hold any character, while a header holds latin-1 only — a name outside it answered 500. RFC 6266 / 5987: an ASCII
`filename` for every reader, and `filename*` (UTF-8) beside it when the name needs it."""
from __future__ import annotations

import re
import unicodedata
from typing import Any
from urllib.parse import quote

from fastapi import Response

# Never in a header or a file's name: controls (a line break would end the header) and path separators.
_UNSAFE = re.compile(r"[\x00-\x1f\x7f-\x9f/\\]+")


def content_disposition(name: str, *, inline: bool = False) -> str:
    """`attachment; filename="PO-1.pdf"`; a name beyond plain ASCII adds `filename*=UTF-8''…`."""
    clean = _UNSAFE.sub("_", name).strip() or "file"
    # é → e; what has no ASCII form, and a quote or a percent (read differently by browsers), → _
    plain = "".join(c for c in unicodedata.normalize("NFKD", clean) if not unicodedata.combining(c))
    ascii_name = re.sub(r'[^\x20-\x7e]+|["%]+', "_", plain)
    head = f'{"inline" if inline else "attachment"}; filename="{ascii_name}"'
    return head if ascii_name == clean else f"{head}; filename*=UTF-8''{quote(clean, safe='')}"


async def read_upload(file: Any, limit: int) -> bytes:
    """What a person sent, at most one byte past the limit: enough for the service to refuse it, never the whole of a huge file."""
    return await file.read(limit + 1)


# A downloaded file is never a page (record-files.md §6.6): if a browser ever opened it, it runs nothing, loads nothing
# and is kept in no shared cache. Not on an inline answer: a sandboxed document is refused by the browser's PDF viewer.
DOWNLOAD_HEADERS = {"Content-Security-Policy": "default-src 'none'; sandbox", "Cache-Control": "private, no-store"}


class FileResult(Response):
    def __init__(self, content: bytes, name: str, *, media_type: str, inline: bool = False) -> None:
        # nosniff: the browser keeps to the type given, never guesses one from the bytes (an HTML file sent as data)
        super().__init__(content, media_type=media_type, headers={"Content-Disposition": content_disposition(name, inline=inline),
                                                                  "X-Content-Type-Options": "nosniff",
                                                                  **({} if inline else DOWNLOAD_HEADERS)})
