"""The ReportLab adapter of the renderer port (docs/design/record-pdf.md §4.2): a Document drawn with the shared layout
(uniops_base/pdf.py). With pdf.py, the only place that imports reportlab (tests/test_documents.py walks the imports).
Every value reaches the layout as text and is escaped there (pdf.text): a value is never read as markup.

    use_renderer(ReportLabRenderer(Company("UniOps Demo", []), paper=settings.DOCUMENT_PAPER))
"""
from __future__ import annotations

from typing import Any

from uniops_base import pdf
from uniops_base.documents.model import Cards, Closing, Company, Document, Gap, Note, Section, Table
from uniops_base.documents.port import DocumentTooLarge, RenderLimits, Rendered

THEMES = {"blue": pdf.BLUE, "gold": pdf.GOLD, "green": pdf.GREEN, "grey": pdf.GREY, "teal": pdf.TEAL}


class ReportLabRenderer:
    media_type = "application/pdf"
    extension = "pdf"
    name = "ReportLab"

    def __init__(self, company: Company, *, paper: str = "letter") -> None:
        if paper not in pdf.PAPERS:
            raise ValueError(f"paper {paper!r}: one of {sorted(pdf.PAPERS)}")
        self.company, self.paper = company, paper

    def render(self, doc: Document, *, limits: RenderLimits) -> Rendered:
        company = doc.company or self.company
        theme = THEMES[doc.theme]
        story: list[Any] = [pdf.header(company, theme, doc.title, doc.number, facts=doc.facts, party=doc.party)]
        for b in doc.blocks:  # a gap before each block (a Gap is its own)
            drawn = self._block(b, theme)
            story.extend(([] if isinstance(b, Gap) or not drawn else [pdf.gap()]) + drawn)
        try:
            data, pages = pdf.build_counted(story, company=company, title=doc.title, theme=theme,
                                            footer=f"{doc.title} {doc.number}", max_pages=limits.pages,
                                            paper=self.paper)
        except pdf.TooManyPages as e:
            raise DocumentTooLarge("pages", e.limit) from None
        return Rendered(data, pages)

    @staticmethod
    def _block(b: Any, theme: pdf.Theme) -> list[Any]:
        if isinstance(b, Section):
            return [pdf.section(b.title, b.subtitle, theme), pdf.gap(2)]
        if isinstance(b, Cards):
            return [pdf.cards(list(b.cards), theme, shade_last=b.shade_last)] if b.cards else []
        if isinstance(b, Table):
            if not b.rows and b.foot is None:
                return []
            out: list[Any] = [pdf.items(b.cols, b.rows, theme, subtotals=b.subtotals, foot=b.foot)]
            if b.more:
                out += [pdf.gap(1.5), pdf.p(f"... {b.more} more rows not printed", 7.5, color=pdf.MUTED)]
            return out
        if isinstance(b, Closing):
            return [pdf.closing(b.notes_title, b.notes, b.box, theme, lead=b.lead)]
        if isinstance(b, Note):
            return [pdf.note(b.text, theme)]
        if isinstance(b, Gap):
            return [pdf.gap(b.mm)]
        raise TypeError(f"not a document block: {type(b).__name__}")

    def status(self) -> dict[str, Any]:
        st = pdf.cjk_font_status()
        return {"ok": bool(st["ok"]), "says": st["says"], "path": st["path"]}
