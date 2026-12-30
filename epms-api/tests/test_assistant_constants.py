"""app/services/assistant_constants.py copies fixed values out of the EPMS modules
that own them, so the Assistant's brain can leave epms-api without those modules.
A copy can fall behind: whoever changes a value at its owner (a new role, task
type, status, report ...) must change the copy too, and these tests say so."""
import ast
import inspect

import pytest

from app.api.v1 import gr
from app.core import po_facts
from app.crud import current_step
from app.models import assistant_saved_question
from app.services import (assistant_constants, doc_type_guide, document_chain,
                          guide_view, po_action_check, report_lineage, rule_facts,
                          workflow_view)

# The name in assistant_constants -> the value at its owner.
OWNED_VALUES = {
    "ROLE_LABELS": current_step.ROLE_LABELS,
    "PROCESS_LABELS": guide_view.PROCESS_LABELS,
    "SUPPORTED_PROCESSES": guide_view.SUPPORTED_PROCESSES,
    "TASK_TYPE_LABELS": guide_view.TASK_TYPE_LABELS,
    "MAX_SAVED_QUESTIONS": assistant_saved_question.MAX_SAVED_QUESTIONS,
    "PASSED_MATCHING": po_facts.PASSED_MATCHING,
    "SERVICE_GR_PO_STATUSES": gr.SERVICE_GR_PO_STATUSES,
    "PHYSICAL_GR_PO_STATUSES": gr.PHYSICAL_GR_PO_STATUSES,
    "CHAIN_DOC_TYPES": document_chain.SUPPORTED,
    "DOC_TYPE_ENTITY": document_chain._ENTITY,
    "PREFIX_TYPES": document_chain.PREFIX_TYPES,
    "STATUS_LABELS": document_chain.STATUS_LABELS,
    "WORKFLOW_DOC_TYPES": workflow_view.SUPPORTED,
    "WORKFLOW_NUMBER_ATTR": {k: workflow_view.number_attr(k) for k in workflow_view._SPEC},
    "REPORT_LINEAGE_REPORTS": report_lineage.SUPPORTED,
    "DOC_TYPE_GUIDE_KINDS": doc_type_guide.SUPPORTED,
    "PO_ACTIONS": po_action_check.ACTIONS,
    "CANNOT_PREPAY_PATTERNS": rule_facts._CANNOT_PREPAY,
    "CAN_PREPAY_PATTERNS": rule_facts._CAN_PREPAY,
}


def _shape(value):
    """`value` with every type and every order made explicit."""
    if isinstance(value, dict):
        return (type(value), [(_shape(k), _shape(v)) for k, v in value.items()])
    if isinstance(value, (tuple, list)):
        return (type(value), [_shape(v) for v in value])
    return (type(value), value)


@pytest.mark.parametrize("name", sorted(OWNED_VALUES))
def test_constant_equals_its_owner_in_value_type_and_order(name):
    assert _shape(getattr(assistant_constants, name)) == _shape(OWNED_VALUES[name])


def test_role_label_answers_as_its_owner():
    for role in [*current_step.ROLE_LABELS, "gm", "opm", "some_new_role", "x", ""]:
        assert assistant_constants.role_label(role) == current_step.role_label(role), role


def test_task_type_label_answers_as_its_owner():
    for key in [*guide_view.TASK_TYPE_LABELS, "approve_exp", "approve_trv", "vms_confirm_training",
                "brand_new", "x", "", None]:
        assert assistant_constants.task_type_label(key) == guide_view.task_type_label(key), key


def test_status_label_answers_as_its_owner():
    statuses = {s for labels in document_chain.STATUS_LABELS.values() for s in labels}
    for doc_type in [*document_chain.STATUS_LABELS, "agreement", "pr", "unknown"]:
        for status in [*sorted(statuses), "brand_new", "", None]:
            assert (assistant_constants.status_label(doc_type, status)
                    == document_chain._label(doc_type, status)), (doc_type, status)


def test_every_name_in_the_module_is_compared_and_it_imports_nothing():
    tree = ast.parse(inspect.getsource(assistant_constants))
    constants, functions = set(), set()
    for node in tree.body:
        if isinstance(node, ast.Assign):
            constants |= {t.id for t in node.targets if isinstance(t, ast.Name)}
        elif isinstance(node, ast.AnnAssign):
            constants.add(node.target.id)
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.add(node.name)
    assert constants == set(OWNED_VALUES)
    assert functions == {"role_label", "status_label", "task_type_label"}
    assert not [n for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
