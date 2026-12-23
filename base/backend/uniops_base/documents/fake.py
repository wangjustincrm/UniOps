"""A renderer for tests (docs/design/record-pdf.md §4.2): keeps every document it was given, answers fixed bytes. A test
of what is printed asserts on the Document (which fields, which values), not on text pulled out of a PDF."""
from __future__ import annotations

import threading
from typing import Any

from uniops_base.documents.model import Document
from uniops_base.documents.port import DocumentTooLarge, RenderLimits, Rendered


class FakeRenderer:
    media_type = "application/pdf"
    extension = "pdf"
    name = "Fake"

    def __init__(self, *, pages: int = 1, data: bytes = b"%PDF-1.4 fake\n%%EOF\n", hold: threading.Event | None = None
                 ) -> None:
        self.pages, self.data, self.hold = pages, data, hold
        self.documents: list[Document] = []
        self.started = threading.Semaphore(0)   # released once per drawing that began
        self.running = 0
        self._lock = threading.Lock()

    @property
    def last(self) -> Document:
        return self.documents[-1]

    def render(self, doc: Document, *, limits: RenderLimits) -> Rendered:
        with self._lock:
            self.documents.append(doc)
            self.running += 1
        self.started.release()
        try:
            if self.hold is not None:
                self.hold.wait(30)   # a slow drawing: until the test lets it end
            if self.pages > limits.pages:
                raise DocumentTooLarge("pages", limits.pages)
            return Rendered(self.data, self.pages)
        finally:
            with self._lock:
                self.running -= 1

    def status(self) -> dict[str, Any]:
        return {"ok": True, "says": None}
