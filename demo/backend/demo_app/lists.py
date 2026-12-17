"""The demo's lists that keep saved views and table settings: one registry for both stores (the base's views.py and
table_settings.py). Changing a list's table settings (for everyone) takes the key that changes the list's records:
whoever may add and change contacts may set how the Contacts list behaves."""
from uniops_base.table_settings import TableSettingsService
from uniops_base.views import ViewService

from demo_app.contacts.permissions import MANAGE
from demo_app.contacts.service import ContactService
from demo_app.db import DemoTableSetting, DemoUserView

LISTS = {"contacts": ContactService}


class DemoViews(ViewService):
    model = DemoUserView
    lists = LISTS


class DemoTableSettings(TableSettingsService):
    model = DemoTableSetting
    lists = LISTS
    write_permission = MANAGE
