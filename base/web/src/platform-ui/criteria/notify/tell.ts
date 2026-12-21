const lower = (s: string) => s.slice(0, 1).toLowerCase() + s.slice(1)

/** Who a rule tells, in its sentence's words (the server's NotificationRuleService._tell): never an external address,
 *  only how many. */
export function tellWords(to: { users: string[]; roles: string[]; record: string[]; external?: unknown }): string[] {
  const n = new Set(String(to.external ?? '').split(/[\s,;]+/).filter(Boolean).map((a) => a.toLowerCase())).size
  return [...to.users, ...to.roles.map((r) => `everyone with the role ${r}`), ...to.record.map((r) => `the record's ${lower(r)}`),
    ...(n ? [`${n} external address${n === 1 ? '' : 'es'}`] : [])]
}
