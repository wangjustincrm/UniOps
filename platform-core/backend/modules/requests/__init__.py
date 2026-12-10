"""Business module `requests`: a person asks for something in one category, another person decides (DELIVERY_PLAN
stage 3, first slice). The reference for a record with a life: rules in the root, actions on the service, and a
question to another module.

Public surface for other modules: ``modules.requests.contracts`` only (D0-1).
"""

from pathlib import Path

SCHEMA = "requests"
MIGRATIONS = Path(__file__).resolve().parent / "migrations" / "versions"
