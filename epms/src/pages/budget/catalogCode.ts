/** Category / account codes: what budget-api accepts (schemas/catalog.py,
 *  ^[A-Za-z0-9_-]+$). Written for an HTML `pattern`, which browsers compile
 *  with the v flag: there the "-" must be escaped or the pattern is invalid
 *  and silently ignored (ISS-0420). */
export const CODE_PATTERN = '[A-Za-z0-9_\\-]+'
export const CODE_HINT = 'Letters, digits, _ and - only'
