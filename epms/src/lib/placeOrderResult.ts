// Place Order → the last step of the dialog (PT-005, ISS-0386). The order is
// placed even when the PO email cannot be sent; the page used to say "Email
// Sent" all the same. The answer of POST /po/{id}/place-order now says whether
// the email went out (place_order_email_sent).

export interface PlaceOrderResult {
  tone: 'success' | 'warning'
  title: string
  lines: string[]
}

export function placeOrderResult(
  method: 'email' | 'online', emailSent: boolean | null | undefined, to: string,
): PlaceOrderResult {
  const issued = 'PO status updated to Issued.'
  if (method === 'online') return { tone: 'success', title: 'Order Confirmed', lines: [issued] }
  if (emailSent === false) {
    return {
      tone: 'warning',
      title: 'Order Placed — Email Not Sent',
      lines: [
        `The PO email to ${to} could not be sent, so the vendor has not received the order.`,
        issued,
        'Download the PO PDF under Attachments and send it to the vendor from your own mailbox.',
      ],
    }
  }
  return { tone: 'success', title: 'Email Sent — Order Placed', lines: [`PO email sent to ${to}.`, issued] }
}
