/**
 * Editing a courier invoice line's tracking numbers on its invoice page
 * (FRT-007: on an unfinalised invoice each line's tracking numbers can be
 * changed). A shipment / adjustment line whose numbers change is then matched
 * again by its new numbers on the server (ISS-0297), and the page says so on
 * the line when its shipment or cost center changed.
 */

/** The server's form of a tracking number (crud.freight.normalize_tracking):
 *  spaces, hyphens and dots out, upper case. */
export function normalizeTracking(raw: string): string {
  return raw.replace(/[\s\-.]/g, '').toUpperCase()
}

/** "A, B; C" → ['A', 'B', 'C'] — the same split the upload review form uses. */
export function splitPackages(raw: string): string[] {
  return raw.split(/[,;\s]+/).map((x) => x.trim()).filter(Boolean)
}

/** The line's package numbers other than its lead tracking number. */
export function otherPackages(line: { tracking_no: string | null; package_tracking_nos: string[] }): string[] {
  return line.package_tracking_nos.filter((p) => p !== line.tracking_no)
}

/**
 * The line PATCH body for the tracking numbers typed, or null when there is
 * nothing to send: the numbers are the line's own (any PATCH marks the line
 * set by hand, so leaving the field unchanged must not send one), or the lead
 * number was emptied (the field then goes back to the saved value, like an
 * emptied amount).
 *
 * Both fields go together: sent alone, a new lead number would be added in
 * front of the old package list and the old lead number would stay on the line.
 */
export function trackingEdit(
  line: { tracking_no: string | null; package_tracking_nos: string[] },
  leadRaw: string,
  othersRaw: string,
): { tracking_no: string; package_tracking_nos: string[] } | null {
  const lead = normalizeTracking(leadRaw)
  if (!lead) return null
  const others: string[] = []
  for (const p of splitPackages(othersRaw).map(normalizeTracking)) {
    if (p && p !== lead && !others.includes(p)) others.push(p)
  }
  const current = otherPackages(line)
  if (lead === (line.tracking_no ?? '') && others.length === current.length &&
      others.every((p, i) => p === current[i])) return null
  return { tracking_no: lead, package_tracking_nos: [lead, ...others] }
}

/** What the line looked like before / after a tracking-number edit. */
export interface MatchedLine {
  shipment_id: string | null
  cost_center_id: string | null
  cost_center_code: string | null
  cost_center_name: string | null
  match_status: string
}

const ccText = (l: MatchedLine) =>
  l.cost_center_code ? `${l.cost_center_code}${l.cost_center_name ? ` — ${l.cost_center_name}` : ''}` : null

/**
 * ISS-0297: a line whose tracking number changes is matched again by the new
 * number (the server applies Auto-match's rule to it), so its shipment and
 * cost center can change. Tong asked for this to be said on the line, so a
 * cost center chosen by hand is never replaced without notice. Null when
 * neither the shipment nor the cost center changed.
 */
export function trackingChangeNotice(before: MatchedLine, after: MatchedLine): string | null {
  const shipmentChanged = before.shipment_id !== after.shipment_id
  const ccChanged = before.cost_center_id !== after.cost_center_id
  if (!shipmentChanged && !ccChanged) return null
  const parts: string[] = []
  if (!after.shipment_id) {
    parts.push('Tracking number changed: no registered shipment has this number, so the line is Not registered.')
  } else if (after.match_status === 'duplicate_billing') {
    parts.push('Tracking number changed: the line now matches a shipment already billed on another invoice (Billed before).')
  } else if (after.match_status === 'project') {
    parts.push('Tracking number changed: the line now matches a project shipment.')
  } else {
    parts.push('Tracking number changed: the line now matches the shipment registered under this number.')
  }
  if (ccChanged) {
    const from = ccText(before)
    const to = ccText(after)
    if (from && to) parts.push(`Cost center changed from ${from} to ${to}. Choose another one if needed.`)
    else if (from) parts.push(`Cost center ${from} was removed — choose a cost center.`)
    else if (to) parts.push(`Cost center set to ${to}. Choose another one if needed.`)
  }
  return parts.join(' ')
}
