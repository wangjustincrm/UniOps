"""The entities the assistant can be asked about, as their services define them.

No YAML and no models here: each service gives out its own definitions (GET
/assistant-data/definitions — names, labels, kinds; no data, the same for everyone) and
they are kept in the package's registry under the names the assistant's code uses.
assistant_port.refresh() reads them.
"""
from uniops_assistant_query.ontology import (  # noqa: F401
    BOOL, DATE, DATETIME, ENUM, INT, MONEY, REGISTRY, TEXT, Entity, Field, Link, Metric, get_entity,
)
from uniops_assistant_query.schema import entity_of

# The order the planner is shown them in (it was the order of epms-api's ontology files):
# EPMS's own, finance, MRP, master data, the system settings EPMS serves, budget.
_SETTINGS = ("user", "department", "cost_center", "role_permission")
_RANK = {"epms": 0, "finance": 1, "mrp": 2, "mdm": 3, "settings": 4, "budget": 5}


def install(by_module: dict[str, list[dict]]) -> dict[str, str]:
    """Put these definitions in the registry; returns which module serves each entity.
    A module left out keeps what it last defined."""
    for module, raw in by_module.items():
        for e in raw:
            REGISTRY[e["name"]] = entity_of(e)
            _OWNER[e["name"]] = module
        for gone in [n for n, m in _OWNER.items() if m == module and n not in {e["name"] for e in raw}]:
            REGISTRY.pop(gone, None)
            _OWNER.pop(gone)

    def rank(name: str) -> int:
        return _RANK["settings" if name in _SETTINGS else _OWNER[name]]
    ordered = {n: REGISTRY[n] for n in sorted(REGISTRY, key=rank)}   # stable: a service's own order
    REGISTRY.clear()
    REGISTRY.update(ordered)
    return dict(_OWNER)


_OWNER: dict[str, str] = {}
