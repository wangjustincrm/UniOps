# uniops-assistant-query

The AI Assistant's query engine and ontology machinery, shared by every service
that answers the Assistant. Step 1 of the assistant-api split (2026-11-23):
moved out of epms-api **unchanged**.

| Module | What it is | Moved from |
|---|---|---|
| `engine` | Validates and executes a controlled query (entity, fields, filters, metrics) — the planner never writes SQL | `epms-api/app/services/controlled_query.py` |
| `ontology` | Field kinds, entity shapes, the strict YAML loader (`build`), `may_view`, and the registry the engine reads (`install`, `REGISTRY`) | the generic half of `epms-api/app/core/ontology.py` |
| `doc_numbers` | Document-number formats and normalisation | `epms-api/app/core/doc_numbers.py` |
| `plant_time` | The plant's time zone (`company_config.timezone`) | `epms-api/app/core/plant_time.py` |
| `schema` | `describe()`: the entities (fields, metrics, links) a caller may query — what the planner is shown (step 2) | `epms-api/app/api/v1/assistant_query.py` |
| `router` | `assistant_data_router()`: a module's `GET /assistant-data/schema` and `POST /assistant-data/query`, given the entities it serves (step 2) | new |
| `answers` | `Answers`, `answers_router()`: what a module answers by name, `POST /assistant-data/answer/{name}` (step 3.7) | new |
| `rules` | `RuleSet`: a service's rule cards (`app/knowledge/rules/*.yaml`), and its part of the rule book | `epms-api/app/services/rule_registry.py` |

## What stays in each service

Only what that service can know: its ORM classes, its **row scopes** (who may
see which row — the same functions its own list pages use) and the YAML files
describing its data. A service builds and installs its registry once at import:

```python
from uniops_assistant_query.ontology import build, install
install(build(ONTOLOGY_FILES, MODELS, SCOPES))
```

Permission rules are never copied into this package.

## Serving the assistant from a module

A module that answers the assistant registers its entities (above) and mounts
`assistant_data_router(own=..., module=..., session_dep=..., user_dep=...)`.
`own` is the set of entities it serves itself (`own_entities(dir, files)`);
entities it registers only so its links can reach them are not served.
Visibility is the entity's permission keys (`may_view`) and the module's own row
scopes — the router decides nothing. Endpoints: epms-api, budget-api and mrp-api
under `/api/v1/assistant-data`, finance-api under `/finance/v1/...`, mdm-api under
`/mdm/v1/...`. expense-api (`/api/v1/assistant-data`) serves only answers: OA's rule cards.

## Old import paths

`app.services.controlled_query`, `app.core.doc_numbers` and `app.core.plant_time`
in epms-api are aliases of these modules (the same module object, not a copy),
so existing imports and tests keep working.

## Installing

Like `packages/authz`: each service's Dockerfile copies this directory and
`pip install`s it. Changing this package means rebuilding every service image
that installs it.