// What a save on Admin → Custom Forms may do (OA.md CFM-001, CFM-005).
//
// The page used to decide by the code alone: a new form with a code that was
// already known was sent as an update and replaced the old form, fields and
// all; and a form with only a name or only a code was skipped while the page
// said "Forms saved." (ISS-0375). Now a form knows whether it is stored.

export interface EditedForm {
  code: string
  name: string
  description?: string | null
  fields: unknown[]
  /** The code this form is stored under; absent on a form not saved yet. */
  saved_code?: string
}

export interface StoredForm { code: string; name: string }

export interface FormProblem { name?: string; code?: string }

const key = (code: string) => code.trim().toUpperCase()

/** Just "Add Form", nothing entered: there is nothing to save or to lose. */
export function isBlankForm(f: EditedForm): boolean {
  return !f.saved_code && !f.code.trim() && !f.name.trim()
    && !(f.description ?? '').trim() && f.fields.length === 0
}

/** What stops each form from being saved, by its place in the list. `stored`
 *  is every form on the server, so a form removed from the list still holds
 *  its code (it is only deactivated). */
export function formProblems(forms: EditedForm[], stored: StoredForm[]): FormProblem[] {
  return forms.map((f, i) => {
    if (isBlankForm(f)) return {}
    const problem: FormProblem = {}
    const own = stored.find((s) => s.code === f.saved_code)
    // A form stored without a name must stay saveable.
    if (!f.name.trim() && !(own && !own.name.trim())) problem.name = 'Enter a form name.'
    if (!f.code.trim()) {
      problem.code = 'Enter a code.'
    } else if (f.code !== f.saved_code) {
      const onServer = stored.find((s) => key(s.code) === key(f.code))
      const inList = forms.slice(0, i).some((o) => key(o.code) === key(f.code))
      if (onServer) {
        const listed = forms.some((o) => o.saved_code === onServer.code)
        problem.code = `Code ${f.code} is already used by the form "${onServer.name}"`
          + `${listed ? '' : ' (removed from this list, but kept as inactive)'}. Enter another code.`
      } else if (inList) {
        problem.code = `Code ${f.code} is entered twice. Enter another code.`
      }
    }
    return problem
  })
}
