// Place Order → the last step of the dialog (PT-005, ISS-0386). The order is
// placed even when the PO email cannot be sent; the page used to say "Email
// Sent" all the same. The answer of POST /po/{id}/place-order now says whether
// the email went out (place_order_email_sent), and the PO keeps a "not sent"
// mark (vendor_email_failed_at / vendor_email_error) until Resend Email.

export interface PlaceOrderResult {
  tone: 'success' | 'warning'
  title: string
  lines: string[]
}

export function placeOrderResult(
  method: 'email' | 'online', emailSent: boolean | null | undefined, to: string,
  reason?: string | null,
): PlaceOrderResult {
  const issued = 'PO status updated to Issued.'
  if (method === 'online') return { tone: 'success', title: 'Order Confirmed', lines: [issued] }
  if (emailSent === false) {
    return {
      tone: 'warning',
      title: 'Order Placed — Email Not Sent',
      lines: [
        `The PO email to ${to} could not be sent, so the vendor has not received the order.`,
        ...(reason ? [`Reason: ${reason}`] : []),
        issued,
        'Use Resend Email on the PO to try again, or download the PO PDF under Attachments and send it to the vendor from your own mailbox.',
      ],
    }
  }
  return { tone: 'success', title: 'Email Sent — Order Placed', lines: [`PO email sent to ${to}.`, issued] }
}

// Resend Email (ISS-0386): an order placed by email that has not ended. The
// page also asks for the Place Order roles (PT-002); the API checks
// epms.po.write, as it does for Place Order.
export function canResendPoEmail(po: {
  place_order_method?: string | null
  status: string
  vendor_email_failed_at?: string | null
}): boolean {
  // Only while the vendor email is marked not sent (Cassie 15/12/2026): a sent
  // PO is never mailed twice by mistake.
  return po.place_order_method === 'email' && !!po.vendor_email_failed_at
    && !['cancelled', 'closed'].includes(po.status)
}
