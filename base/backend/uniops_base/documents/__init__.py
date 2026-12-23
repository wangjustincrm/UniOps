"""Printed documents without a renderer (docs/design/record-pdf.md): the model a service builds (model.py), the value
formats (formats.py), the renderer port and the limits (port.py), and printing a record (printing.py). The ReportLab
adapter (reportlab_renderer.py) is imported only by the composition root."""
from uniops_base.documents.formats import day, money, qty
from uniops_base.documents.model import (Card, Cards, Cell, Closing, Col, Company, Document, Gap, Note, Section, Table,
                                         table, texts)
from uniops_base.documents.port import (DEFAULT_LIMITS, DocumentRenderer, DocumentTooLarge, RenderLimits, Rendered,
                                        renderer, use_renderer)

__all__ = ["DEFAULT_LIMITS", "Card", "Cards", "Cell", "Closing", "Col", "Company", "Document", "DocumentRenderer",
           "DocumentTooLarge", "Gap", "Note", "RenderLimits", "Rendered", "Section", "Table", "day", "money", "qty",
           "renderer", "table", "texts", "use_renderer"]
