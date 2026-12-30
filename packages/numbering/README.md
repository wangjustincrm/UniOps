# uniops-numbering

One shared way for UniOps backend services to issue document numbers
(PR, PO, GR, PA, AGR, INV, AP, AR, RCP, BP, VC, JV, EXP, TRV, MIL, ...).

## Rule

A number, once issued, is never issued again, not even after its document is
deleted. Cancelled documents keep their numbers. (Cassie, 2026-12-07;
ISS-0332, ISS-0333, ISS-0334; OA ISS-0328.)

## Use

```python
from uniops_numbering import next_number
from app.models.document_counter import DocumentCounter

number = await next_number(db, PurchaseRequest.number, f"PR-{today}-", 4,
                           counter=DocumentCounter)
```

`counter` is the service's own counter table (`prefix` primary key,
`last_value` integer):

| service     | table                     |
|-------------|---------------------------|
| epms-api    | `document_counters`       |
| finance-api | `finance_number_counters` |
| expense-api | `expense_number_counters` |

A new service adds its own counter table in its own migration and passes it.
Never copy the function into a service, and never number documents with
`count(*) + 1` or `max + 1` alone: both re-issue a deleted document's number.

## Wiring

- Dockerfile: `COPY packages/numbering /packages/numbering` and
  `RUN pip install --no-cache-dir /packages/numbering`
- docker-compose.dev.yml: mount `./packages/numbering:/packages/numbering`
