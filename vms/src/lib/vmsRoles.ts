import { roleLabel } from '@uniops/shell'

// Task roles that exist only in VMS (ISS-0307: the Task Inbox and the approval
// panel showed raw codes like "vms host" / "zone manager"). Names are the VMS
// role names of VMS.md §1.3 / §3.1 ("Host", "Zone Manager", "HR Training
// Contact", "Janitor PPE Contact"). `quality_manager` is the legacy alias of
// the Zone Manager step (PORTAL.md §5.8 "Quality Manager (legacy ...)").
// Task codes: vms-api/app/services/visit_tasks.py, compliance.py::_TASK_ROLE.
export const VMS_ROLE_LABELS: Readonly<Record<string, string>> = {
  vms_host: 'Host',
  zone_manager: 'Zone Manager',
  quality_manager: 'Quality Manager',
  vms_training_contact: 'HR Training Contact',
  vms_ppe_contact: 'Janitor PPE Contact',
}

/** A task's assigned role as people read it: the VMS name for a VMS-local
 *  role, otherwise the company-wide label from @uniops/shell
 *  (dept_manager -> "Department Manager"). */
export function vmsRoleLabel(code?: string | null): string {
  if (!code) return ''
  return VMS_ROLE_LABELS[code] ?? roleLabel(code)
}
