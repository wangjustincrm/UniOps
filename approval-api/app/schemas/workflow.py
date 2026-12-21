from pydantic import BaseModel


class WorkflowNodeDef(BaseModel):
    id: str
    role: str
    label: str
    # PO sign-off only: where this step's signature is drawn on the PO PDF —
    # "initials" (between the two signature blocks) or "signature" (our side's
    # block). None means the step is still signed, but does not appear on the
    # vendor-facing document; the PDF has exactly those two places.
    sig_slot: str | None = None
    # Set when this step does not always run: the stored definition has no such
    # flag, because _should_skip_step decides per document at runtime. Anything
    # describing the process to a person needs it, or every step reads as
    # mandatory. False means it always runs.
    conditional: bool = False
    condition: str | None = None


class OverBudgetRule(BaseModel):
    """What happens to a PR that is over budget, as Budget Config stands now."""
    mode: str
    mode_label: str
    # Steps put in front of the normal chain for an over-budget PR, in order.
    added_steps: list[WorkflowNodeDef]
    blocks_submission: bool
    # Whether the PR form demands a written justification from an over-budget
    # requester. Stated because "no extra steps" (allow) was read as "nothing
    # extra needed at all" and the Assistant said no justification was required
    # (ISS-0025); the form requires one in every mode that lets the PR submit.
    justification_required: bool = False
    note: str


class WorkflowDef(BaseModel):
    doc_type: str
    steps: list[WorkflowNodeDef]
    # PR only: the over-budget rule. Not in `steps` because it does not apply to
    # every PR — only to one whose total exceeds what is left on its budget.
    over_budget: OverBudgetRule | None = None
    # A custom form's chain (cfm_<code>) only: True when the form has its own
    # chain, False when the engine runs the default Custom Form chain for it
    # (OA CFM-003; PRD draft AST-OI-12).
    own_chain: bool | None = None


class AllWorkflowDefs(BaseModel):
    pr: WorkflowDef
    po: WorkflowDef
    pa: WorkflowDef
