"""The demo's lists that keep saved views and table settings: one registry for both stores (the base's views.py and
table_settings.py). Changing a list's table settings (for everyone) takes the key that changes the list's records:
whoever may add and change contacts may set how the Contacts list behaves.

ContactsByUnit: the Home page's chart, contacts per organization unit (one level at a time), active and not. Through the
Contacts list's own query, so each person counts only the contacts they could open (their data rules)."""
from uniops_base.identity.models import OrgUnit
from uniops_base.identity.permissions import ORG_UNITS_READ
from uniops_base.rollup import RollupService
from uniops_base.table_settings import TableSettingsService
from uniops_base.connections import connection_list
from uniops_base.file_register import file_lists
from uniops_base.tasks import task_list
from uniops_base.views import ViewService

from demo_app.connections import SFTP, Connection, JobRun
from demo_app.files import REGISTER
from demo_app.contacts.permissions import MANAGE
from demo_app.contacts.service import ContactService
from demo_app.db import DemoTableSetting, DemoUserView
from demo_app.tasks import Task

LISTS = {"contacts": ContactService}


class DemoViews(ViewService):
    model = DemoUserView
    # All tasks too (tasks.read): its presets (Open, Overdue, Assigned to an inactive person, Closed) and saved views;
    # not its table settings (no one list's key should set how everyone's tasks list behaves)
    lists = {**LISTS, "tasks": task_list(Task), "connections": connection_list(Connection, (SFTP,)),
             **file_lists(REGISTER, JobRun)}


class DemoTableSettings(TableSettingsService):
    model = DemoTableSetting
    lists = LISTS
    write_permission = MANAGE


class ContactsByUnit(RollupService):
    records = ContactService
    tree = OrgUnit
    filed = "org_unit_id"
    tree_read = ORG_UNITS_READ
    split = ("active", (True, False))
