import { describe, expect, it } from 'vitest'
import {
  canApproveVendorCredit, canCancelGr, canCreateGrForPo, canRecallDocument, canSubmitDocument,
  canWithdrawDocument, mayReceiveGoods,
} from './documentActions'

const CREATOR = 'u-creator'
const creator = { id: CREATOR, role: 'procurement_officer' }
const admin = { id: 'u-admin', role: 'system_admin' }
const bystander = { id: 'u-other', role: 'procurement_officer' }

describe('canWithdrawDocument', () => {
  // ISS-0082: a returned PO offered no Withdraw although the engine cancels it.
  it.each(['draft', 'returned', 'submitted'])('offers a %s PO to its creator and System Admin', (status) => {
    const po = { status, created_by: CREATOR }
    expect(canWithdrawDocument('po', po, creator)).toBe(true)
    expect(canWithdrawDocument('po', po, admin)).toBe(true)
  })

  it('does not offer it to someone the engine would refuse', () => {
    // The old gate was "any procurement role" — a colleague got a button
    // that could only end in "Not authorized to cancel".
    expect(canWithdrawDocument('po', { status: 'returned', created_by: CREATOR }, bystander)).toBe(false)
  })

  it('offers a submitted PO to the approver holding it', () => {
    expect(canWithdrawDocument('po', { status: 'submitted', created_by: CREATOR }, bystander, true)).toBe(true)
  })

  it.each(['in_review', 'approved', 'issued', 'rejected', 'cancelled'])('never offers a %s PO', (status) => {
    expect(canWithdrawDocument('po', { status, created_by: CREATOR }, admin, true)).toBe(false)
  })

  it('offers a PA only while draft or returned', () => {
    expect(canWithdrawDocument('pa', { status: 'returned', created_by: CREATOR }, creator)).toBe(true)
    expect(canWithdrawDocument('pa', { status: 'draft', created_by: CREATOR }, creator)).toBe(true)
    expect(canWithdrawDocument('pa', { status: 'submitted', created_by: CREATOR }, admin, true)).toBe(false)
  })
})

describe('canRecallDocument', () => {
  it.each(['submitted', 'in_review'])('offers a %s document to its creator and System Admin', (status) => {
    expect(canRecallDocument({ status, created_by: CREATOR }, creator)).toBe(true)
    expect(canRecallDocument({ status, created_by: CREATOR }, admin)).toBe(true)
  })

  it('does not offer it to anyone else', () => {
    expect(canRecallDocument({ status: 'submitted', created_by: CREATOR }, bystander)).toBe(false)
    expect(canRecallDocument({ status: 'submitted', created_by: null }, { id: null, role: 'requester' })).toBe(false)
  })

  it.each(['draft', 'returned', 'approved', 'active', 'cancelled'])('never offers a %s document', (status) => {
    expect(canRecallDocument({ status, created_by: CREATOR }, admin)).toBe(false)
  })
})

describe('canCancelGr', () => {
  // ISS-0124 / PRD GR-C-004.
  it.each(['pending_ack', 'collection_pending'])('offers a %s GR', (status) => {
    expect(canCancelGr({ status, created_by: CREATOR }, creator, false)).toBe(true)
    expect(canCancelGr({ status, created_by: CREATOR }, admin, false)).toBe(true)
    expect(canCancelGr({ status, created_by: CREATOR }, bystander, true)).toBe(true)
  })

  it('does not offer it to a viewer who neither recorded it nor receives goods', () => {
    expect(canCancelGr({ status: 'pending_ack', created_by: CREATOR }, bystander, false)).toBe(false)
  })

  it.each(['collected', 'confirmed', 'discrepancy', 'cancelled'])('never offers a %s GR', (status) => {
    expect(canCancelGr({ status, created_by: CREATOR }, admin, true)).toBe(false)
  })
})

describe('canSubmitDocument', () => {
  // ISS-0228 / ISS-0245, PRD §3.3.3 + System Admin (Cassie, 2026-12-04).
  it.each(['draft', 'returned'])('offers a %s document to its creator and System Admin', (status) => {
    expect(canSubmitDocument({ status, created_by: CREATOR }, creator)).toBe(true)
    expect(canSubmitDocument({ status, created_by: CREATOR }, admin)).toBe(true)
  })

  it('does not offer it to anyone else who can open the draft', () => {
    // e.g. the creator's Department Manager, or an agreement's Owner
    expect(canSubmitDocument({ status: 'draft', created_by: CREATOR }, bystander)).toBe(false)
    expect(canSubmitDocument({ status: 'returned', created_by: CREATOR }, { id: 'u-owner', role: 'requester' })).toBe(false)
    expect(canSubmitDocument({ status: 'draft', created_by: null }, { id: null, role: 'requester' })).toBe(false)
  })

  it.each(['submitted', 'in_review', 'approved', 'active', 'cancelled'])('never offers a %s document', (status) => {
    expect(canSubmitDocument({ status, created_by: CREATOR }, admin)).toBe(false)
  })
})

describe('canApproveVendorCredit', () => {
  // ISS-0239 (Cassie, 2026-12-04).
  const ap = { id: 'u-ap', role: 'ap_clerk' }
  const pending = { status: 'pending_review', uploaded_by: 'u-ap' }

  it('does not offer Approve to the person who recorded the credit', () => {
    expect(canApproveVendorCredit(pending, ap, true)).toBe(false)
  })

  it('offers it to another holder of Manage Vendor Credits, and to System Admin', () => {
    expect(canApproveVendorCredit(pending, { id: 'u-fbp', role: 'finance_bp' }, true)).toBe(true)
    expect(canApproveVendorCredit({ status: 'pending_review', uploaded_by: 'u-admin' }, admin, true)).toBe(true)
  })

  it('needs the permission and a credit awaiting review', () => {
    expect(canApproveVendorCredit(pending, { id: 'u-fbp', role: 'finance_bp' }, false)).toBe(false)
    expect(canApproveVendorCredit({ status: 'available', uploaded_by: 'u-x' }, admin, true)).toBe(false)
  })
})

describe('who may record a goods receipt (ISS-0370)', () => {
  it('Receive Goods is the only permission that counts', () => {
    expect(mayReceiveGoods({ role: 'warehouse_staff' }, { 'epms.gr.receive': true })).toBe(true)
    // Procurement Manager holds "Create GR" but not Receive Goods: POST /gr refuses.
    expect(mayReceiveGoods({ role: 'procurement_manager' }, { create_gr: true })).toBe(false)
    expect(mayReceiveGoods({ role: 'requester' }, undefined)).toBe(false)
    expect(mayReceiveGoods(admin, undefined)).toBe(true)
    // Held through an additional role: the permission says so, not the main role.
    expect(mayReceiveGoods({ role: 'requester' }, { 'epms.gr.receive': true })).toBe(true)
  })

  it.each([1, 2, 3, 5])('a type %i (goods) PO: receivers only, issued or partially received', (type) => {
    for (const status of ['issued', 'partially_received']) {
      expect(canCreateGrForPo({ type, status }, true, false)).toBe(true)
      expect(canCreateGrForPo({ type, status }, false, true)).toBe(false)
    }
    for (const status of ['approved', 'fully_received', 'nc_milk', 'nc_pending', 'cancelled', 'draft']) {
      expect(canCreateGrForPo({ type, status }, true, true)).toBe(false)
    }
  })

  it('a PO mirrored from NC takes no receipt here, whatever its status', () => {
    for (const status of ['issued', 'partially_received']) {
      expect(canCreateGrForPo({ type: 1, status, source: 'nc' }, true, true)).toBe(false)
      expect(canCreateGrForPo({ type: 1, status, source: null }, true, false)).toBe(true)
    }
  })

  it.each([4, 6])('a type %i (service / project) PO: receivers and the PR requester or owner, from approved', (type) => {
    for (const status of ['approved', 'issued', 'partially_received']) {
      expect(canCreateGrForPo({ type, status }, false, true)).toBe(true)
      expect(canCreateGrForPo({ type, status }, true, false)).toBe(true)
      expect(canCreateGrForPo({ type, status }, false, false)).toBe(false)
    }
    expect(canCreateGrForPo({ type, status: 'fully_received' }, true, true)).toBe(false)
  })
})
