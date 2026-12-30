/** The panel lists at most 8; the card and the Task Inbox count them all
 *  (PRD 3.7, ISS-0387). Says so when there are more. */
export function moreApprovalsText(shown: number, total: number | undefined): string | null {
  return total !== undefined && total > shown ? `Showing ${shown} of ${total}` : null
}
