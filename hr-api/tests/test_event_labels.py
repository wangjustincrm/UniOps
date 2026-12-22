"""Every event kind hr-api writes to a review's Activity has a label in the
HR app (hr/src/lib/performance.ts EVENT_LABEL); a missing one shows the raw
key, e.g. "history_viewed"."""
import re
from pathlib import Path

import pytest

API = Path(__file__).resolve().parents[1] / "app"
LABELS = Path(__file__).resolve().parents[2] / "hr" / "src" / "lib" / "performance.ts"
WRITE = re.compile(r'\blog\(db, \w+, \w+, "([a-z_]+)"(?: if [^,]*? else "([a-z_]+)")?')


def written_kinds() -> set[str]:
    kinds: set[str] = set()
    for path in API.rglob("*.py"):
        for m in WRITE.finditer(path.read_text(encoding="utf-8")):
            kinds |= {k for k in m.groups() if k}
    return kinds


def test_every_event_kind_written_has_a_label_in_the_hr_app():
    if not LABELS.exists():
        pytest.skip(f"{LABELS} is not in this checkout")
    ts = LABELS.read_text(encoding="utf-8")
    block = re.search(r"EVENT_LABEL: Record<string, string> = \{(.*?)\n\}", ts, re.S).group(1)
    labelled = set(re.findall(r"(\w+):\s*'", block))
    kinds = written_kinds()
    assert {"started", "viewed", "history_viewed", "reminder_sent", "printed_for_signature", "outcome_returned"} <= kinds
    assert kinds - labelled == set()
