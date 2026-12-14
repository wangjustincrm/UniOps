"""PUBLIC contract of module `sales`: permission keys and wire DTOs."""

from .dtos import CustomerDto
from .permissions import CUSTOMER_READ, READ

CUSTOMER = "sales.customer"  # the record type key other modules refer to

__all__ = ["CUSTOMER", "CUSTOMER_READ", "CustomerDto", "READ"]
