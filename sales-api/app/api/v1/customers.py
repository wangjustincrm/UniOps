"""Customers (sales.customer.read): the list, a customer with their addresses, the export and the history. Permissions
are checked by the service."""
from app.core.deps import get_uow
from app.platform.crud_router import resource_router
from app.services.config.customers import CustomerService

router = resource_router(CustomerService, uow=get_uow)
