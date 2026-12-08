"""The single rank table read by the layer guard (CORE_DESIGN §3).

Keys are package paths under ``platform_core``; values are ranks written "<layer>.<sub>[letter]".
Code may import only packages of a strictly lower rank; packages of equal rank are siblings and
never import each other. A package's ``api`` submodule ranks at ``API_RANK`` whatever its package.
"""

ROOT = "platform_core"

LAYERS: dict[str, str] = {
    "platform_core.kernel": "0.1",
    "platform_core.records": "1.1",
    "platform_core.data": "2.1",
    "platform_core.auditing": "3.2",
    "platform_core.schema": "3.5",
    "platform_core.identity": "4.1",
    "platform_core.access": "4.2",
    "platform_core.domain": "4.3",
    "platform_core.query": "6.1",
    "platform_core.services": "6.2",
    "platform_core.http": "8.1",
    "platform_core.wiring": "8.3",
}

API_RANK = "8.2"
BOOTSTRAP = "platform_core.bootstrap"

# Files that belong to no package: the root __init__ and this table. They must import nothing.
UNRANKED_FILES: frozenset[str] = frozenset({"platform_core", "platform_core._layers"})


def rank_key(rank: str) -> tuple[int, int, str]:
    """'9.2a' -> (9, 2, 'a'); sub-ranks compare by number, then letter (9.2a < 9.2b < 9.3)."""
    major, _, minor = rank.partition(".")
    digits = "".join(ch for ch in minor if ch.isdigit())
    letters = "".join(ch for ch in minor if ch.isalpha())
    return int(major), int(digits), letters
