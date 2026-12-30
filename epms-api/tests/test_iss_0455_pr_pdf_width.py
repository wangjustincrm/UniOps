"""ISS-0455 C2: the PR PDF Line Items table is as wide as the tables above
(meta grid) and below (total), so it no longer sits narrower and further right."""
import pytest

from app.services.pdf_pr import line_item_col_widths


@pytest.mark.parametrize("n_extra", [0, 1, 2])
def test_line_items_fill_full_width(n_extra):
    W = 500.0
    widths = line_item_col_widths(W, n_extra)
    assert len(widths) == 6 + n_extra
    assert sum(widths) == pytest.approx(W)
    assert all(w > 0 for w in widths)
