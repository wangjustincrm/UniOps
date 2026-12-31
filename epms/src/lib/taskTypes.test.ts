/**
 * taskHref: VMS-owned tasks must leave EPMS.
 *
 * vms-api writes into the SHARED `tasks` table, so its rows reach the EPMS Task
 * Inbox — but EPMS has no page for a visit or a visitor. Before this, HREF_MAP
 * had no vms_* entry and the fallback produced a bare "/<uuid>": every VMS card
 * in the EPMS inbox was a dead link.
 */
import { describe, expect, it, vi } from 'vitest'

vi.mock('@/stores/auth.store', () => ({
  // No session → the handoff helpers return the bare URL (no #__session), which
  // keeps these assertions about ROUTING, not about token encoding.
  useAuthStore: { getState: () => ({ token: null, refreshToken: null, user: null }) },
}))

import { EPMS_INBOX_DOC_TYPES, EPMS_PAGE_DOC_TYPES, TASK_TYPE_LABELS, isEpmsInboxTask, taskHref } from './taskTypes'
import { VMS_URL } from './api'

const VISIT_ID = '11111111-1111-4111-8111-111111111111'
const VISITOR_ID = '22222222-2222-4222-8222-222222222222'

describe('taskHref — VMS doc types', () => {
  it('routes visit-anchored tasks to the VMS visit page', () => {
    for (const type of ['check_out_visitor', 'prepare_ppe', 'approve_visit']) {
      const href = taskHref({ type, document_type: 'vms_visit', document_id: VISIT_ID })
      expect(href).toBe(`${VMS_URL}/${VISIT_ID}`)
    }
  })

  it('routes compliance tasks to the visitor compliance page', () => {
    // document_id is the VISITOR id for these two (services/compliance.py).
    for (const docType of ['vms_train', 'vms_ppe']) {
      const href = taskHref({ type: 'x', document_type: docType, document_id: VISITOR_ID })
      expect(href).toBe(`${VMS_URL}/visitor/${VISITOR_ID}/compliance`)
    }
  })

  it('never emits the bare "/<id>" fallback for a VMS doc type', () => {
    for (const docType of ['vms_visit', 'vms_train', 'vms_ppe']) {
      const href = taskHref({ type: 'x', document_type: docType, document_id: VISIT_ID })
      expect(href.startsWith(VMS_URL)).toBe(true)
      expect(href).not.toBe(`/${VISIT_ID}`)
    }
  })
})

describe('taskHref — EPMS doc types still resolve in-app', () => {
  it('keeps PO/PR/agreement routes relative', () => {
    expect(taskHref({ type: 'approve_po', document_type: 'po', document_id: VISIT_ID }))
      .toBe(`/po/${VISIT_ID}`)
    // 协议:HREF_MAP 里已有 agr,催票任务(chase_agreement_invoice)靠它落地。
    expect(taskHref({ type: 'chase_agreement_invoice', document_type: 'agr', document_id: VISIT_ID }))
      .toBe(`/agreements/${VISIT_ID}`)
  })

  it('sends create_pa to the prefilled PA create page', () => {
    expect(taskHref({ type: 'create_pa', document_type: 'po', document_id: VISIT_ID }))
      .toBe(`/pa/create?poId=${VISIT_ID}`)
  })

  it('sends confirm_receipt to New GR pre-filled with the PO (ISS-0094)', () => {
    expect(taskHref({ type: 'confirm_receipt', document_type: 'po', document_id: VISIT_ID }))
      .toBe(`/gr/new?poId=${VISIT_ID}`)
  })
})

describe('taskHref — PO sign-off', () => {
  const PO_ID = '33333333-3333-4333-8333-333333333333'

  it('routes a sign-off task to the PO it anchors on', () => {
    // document_type is 'posign', not 'po' — the sign-off is a separate workflow
    // over the same row, so its tasks and the PO's own tasks stay apart. The
    // card still has to open the PO.
    for (const type of ['sign_po', 'revise_po_signoff']) {
      expect(taskHref({ type, document_type: 'posign', document_id: PO_ID }))
        .toBe(`/po/${PO_ID}`)
    }
  })

  it('does not fall through to the dead bare-uuid link', () => {
    const href = taskHref({ type: 'sign_po', document_type: 'posign', document_id: PO_ID })
    expect(href).not.toBe(`/${PO_ID}`)
  })
})

describe('TASK_TYPE_LABELS — PO sign-off', () => {
  it('labels both sign-off task types', () => {
    // The inbox falls back to the raw type string, so a missing label shows
    // "sign_po" on the card rather than failing loudly.
    expect(TASK_TYPE_LABELS.sign_po).toBe('Sign Purchase Order')
    expect(TASK_TYPE_LABELS.revise_po_signoff).toBe('Revise PO Sign-off')
  })
})

describe('taskHref — NC purchase-sync error tasks', () => {
  // These carry document_type 'nc_sync' and a RUN id, not a document id: their
  // subject is an NC order that never made it into EPMS. Without a branch of
  // their own they fall through to the bare "/<uuid>" dead link.
  const RUN_ID = '7c2f4f0e-1f1b-4a0b-9d0a-0f6a1f2b3c4d'

  it('sends a missing-vendor task to the vendor registry, where the fix is', () => {
    expect(taskHref({ type: 'import_erp_vendor', document_type: 'nc_sync', document_id: RUN_ID }))
      .toBe('/vendors')
  })

  it('sends every other sync error to the Portal NC sync panel', () => {
    const href = taskHref({
      type: 'resolve_nc_sync_error', document_type: 'nc_sync', document_id: RUN_ID,
    })
    expect(href).toMatch(/^https?:\/\//)          // absolute → full-page handoff
    expect(href).toContain('/admin?section=nc_sync')
  })

  it('never produces the bare-uuid dead link', () => {
    for (const type of ['import_erp_vendor', 'resolve_nc_sync_error']) {
      expect(taskHref({ type, document_type: 'nc_sync', document_id: RUN_ID }))
        .not.toBe(`/${RUN_ID}`)
    }
  })
})

describe('TASK_TYPE_LABELS — NC purchase-sync error tasks', () => {
  it('labels both error task types', () => {
    expect(TASK_TYPE_LABELS.import_erp_vendor).toBe('Import ERP Vendor')
    expect(TASK_TYPE_LABELS.resolve_nc_sync_error).toBe('Resolve NC Sync Error')
  })
})

describe('taskHref — JV validation findings', () => {
  // Same shape as the NC sync errors: document_type is not a document, and
  // document_id is the sync RUN that reported the findings. The destination is
  // the Finance page that lists them, reached by full-page handoff.
  const RUN_ID = '3a1c9f2e-6b7d-4c8a-9e0f-1b2c3d4e5f60'
  const task = { type: 'resolve_jv_validation', document_type: 'jv_validation', document_id: RUN_ID }

  it('sends the task to the Finance JV Validation page', () => {
    const href = taskHref(task)
    expect(href).toMatch(/^https?:\/\//)              // absolute → full-page handoff
    expect(href).toContain('/finance/jv-validation')
  })

  it('never produces the bare-uuid dead link', () => {
    expect(taskHref(task)).not.toBe(`/${RUN_ID}`)
    expect(taskHref(task)).not.toContain(RUN_ID)      // the run id is not a page
  })

  it('labels the type', () => {
    expect(TASK_TYPE_LABELS.resolve_jv_validation).toBe('Resolve JV Validation Findings')
  })
})

describe('taskHref — duplicate NC invoices', () => {
  // finance-api ap_duplicate_invoice_tasks.py: document_id is the AP sync run.
  const RUN_ID = '7d2e4f60-1a3b-4c5d-8e9f-0a1b2c3d4e5f'
  const task = { type: 'resolve_ap_duplicate_invoice', document_type: 'ap_duplicate_invoice', document_id: RUN_ID }

  it('sends the task to the Finance AP Duplicate Invoices page', () => {
    const href = taskHref(task)
    expect(href).toMatch(/^https?:\/\//)
    expect(href).toContain('/finance/ap-duplicate-invoices')
    expect(href).not.toContain(RUN_ID)
  })

  it('labels the type', () => {
    expect(TASK_TYPE_LABELS.resolve_ap_duplicate_invoice).toBe('Resolve Duplicate NC Invoices')
  })
})

describe('taskHref — prepaid order invoices', () => {
  const PO_ID = '6d0ba258-4839-4565-b6fa-ec190fa79261'
  const task = { type: 'resolve_ap_prepayment', document_type: 'ap_prepayment', document_id: PO_ID }

  it('sends the task to Finance Accounts Payable, with a label', () => {
    const href = taskHref(task)
    expect(href).toMatch(/^https?:\/\//)
    expect(href).toContain('/finance/ap')
    expect(href).not.toContain(PO_ID)
    expect(TASK_TYPE_LABELS.resolve_ap_prepayment).toBe('Check Prepaid Order Invoices')
  })
})

describe('isEpmsInboxTask — EPMS inbox shows EPMS work only', () => {
  it('keeps every EPMS document type', () => {
    for (const docType of ['pr', 'po', 'gr', 'invoice', 'pa', 'agr', 'posign', 'nc_sync']) {
      expect(isEpmsInboxTask({ document_type: docType })).toBe(true)
    }
  })

  it("drops other modules' tasks — they live in Portal's inbox", () => {
    // OA (claims, mileage, travel expense, travel application, custom forms,
    // retired Direct PA), Finance, VMS. The OA ones are what reached a Finance
    // Manager's EPMS inbox (approve_tra etc., no label, dead link).
    for (const docType of [
      'exp', 'mil', 'trv', 'tra', 'cfm', 'cfm_travel_advance', 'pa_dir',
      'budget_plan', 'jv_validation', 'ap_duplicate_invoice', 'ap_prepayment',
      'vms_visit', 'vms_train', 'vms_ppe',
    ]) {
      expect(isEpmsInboxTask({ document_type: docType })).toBe(false)
    }
  })

  it('drops an unknown document type by default', () => {
    expect(isEpmsInboxTask({ document_type: 'some_future_module' })).toBe(false)
  })

  it('still lets EPMS pages read budget_plan tasks (embedded plan editor Approve gate)', () => {
    expect(EPMS_PAGE_DOC_TYPES.has('budget_plan')).toBe(true)
    for (const docType of EPMS_INBOX_DOC_TYPES) expect(EPMS_PAGE_DOC_TYPES.has(docType)).toBe(true)
    for (const docType of ['exp', 'tra', 'trv', 'mil', 'vms_visit', 'pa_dir']) {
      expect(EPMS_PAGE_DOC_TYPES.has(docType)).toBe(false)
    }
  })
})

describe('overBudgetJustification (ISS-0126)', () => {
  it('reads the justification off an over-budget pre-approval task', async () => {
    const { overBudgetJustification } = await import('./taskTypes')
    expect(overBudgetJustification({
      type: 'approve_pr',
      description: '⚠️ OVER-BUDGET PRE-APPROVAL — PR amount: 60.00\nJustification: Needed for\nthe line 3 repair',
    })).toBe('Needed for\nthe line 3 repair')
  })

  it('an over-budget task without a justification is still recognised', async () => {
    const { overBudgetJustification } = await import('./taskTypes')
    expect(overBudgetJustification({
      type: 'approve_pr',
      description: '⚠️ OVER-BUDGET PRE-APPROVAL — PR amount: 60.00\nJustification: (no justification provided)',
    })).toBe('')
  })

  it('a plain PR approval is not one', async () => {
    const { overBudgetJustification } = await import('./taskTypes')
    expect(overBudgetJustification({
      type: 'approve_pr', description: 'Step 1/3: Department Manager approval required.',
    })).toBeNull()
    expect(overBudgetJustification({ type: 'approve_po', description: 'OVER-BUDGET PRE-APPROVAL' })).toBeNull()
  })
})
