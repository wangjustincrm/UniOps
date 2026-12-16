// base-ui exports that start with a capital letter but draw nothing a person sees on their own: contexts, providers,
// classes. Each name here must still be exported (gallery.test.tsx).
export const NOT_VISUAL: string[] = [
  'ActionRefused', 'ApiError', 'HelpProvider', 'OpenRecordProvider', 'PageActivityContext', 'PermissionProvider',
  'ReadOnlyContext', 'RecordContainerContext', 'RecordFromContext', 'RecordNavContext', 'RecordSheetHostContext',
  'RefCellsProvider', 'SheetDockContext', 'SheetLayerContext', 'ShellNavContext', 'ShellRoutesContext', 'TabActivity', 'ToastProvider', 'TourManager', 'ViewsProvider',
]
