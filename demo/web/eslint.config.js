import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'
import { guardrails } from '@uniops/base-ui/eslint'

export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [js.configs.recommended, tseslint.configs.recommended, reactHooks.configs.flat.recommended, reactRefresh.configs.vite],
    languageOptions: { globals: globals.browser },
  },
  // The base's guardrails (base-ui README, "The guardrails"): the frame may wire the shell; pages and features use
  // the library's components and hooks only.
  ...guardrails({
    shell: ['src/main.tsx', 'src/App.tsx'],
    pages: ['src/HomePage.tsx'],
    features: ['src/contacts/**', 'src/gallery/**'],
    // The gallery is a showcase of the library, not a screen of the app: each exemption below is one group, for the
    // files that need it, with the reason. Everything else in the gallery is held to the feature rules.
    exemptions: [
      { files: ['src/gallery/**'], groups: ['RAW_LAYOUT'],
        why: "the gallery's own frame around each sample (section grid, sample captions) is laid out by hand" },
      { files: ['src/gallery/Gallery.tsx', 'src/gallery/sections/help.tsx'], groups: ['RAW_HEADINGS'],
        why: 'section titles of the gallery itself, and a mock form whose heading carries a help tip' },
      { files: ['src/gallery/memoryClient.ts', 'src/gallery/jobsMemory.ts', 'src/gallery/signInMemory.ts', 'src/gallery/sections/cells.tsx', 'src/gallery/sections/forms.tsx', 'src/gallery/sections/tables.tsx'],
        groups: ['DATES'], why: 'synthetic sample values (dates relative to today) are made here, not shown by hand' },
      { files: ['src/gallery/memoryClient.ts', 'src/gallery/sections/*.tsx'], groups: ['MAX_LINES'],
        why: 'a catalogue: one sample per component, already split one file per section' },
      { files: ['src/gallery/sections/actions.tsx'], groups: ['RAW_TABLES', 'AD_HOC_MESSAGES', 'NO_RAW_DIALOG_IMPORT'],
        why: 'row actions shown in a plain table, the answer of ask() read aloud, and the Dialog primitive itself on display' },
      { files: ['src/gallery/sections/feedback.tsx'], groups: ['NO_RAW_QUERY_IMPORT', 'NO_RAW_ERROR_VIEW_IMPORT'],
        why: 'ErrorView and QueryState are shown over a real query in each state' },
      { files: ['src/gallery/sections/help.tsx'], groups: ['RAW_CONTROLS'],
        why: 'a mock form (a plain select and checkbox) that the help tips are attached to' },
      { files: ['src/gallery/gallery.test.tsx'], groups: ['NO_TOAST_IMPORT', 'NO_RAW_SHEET_IMPORT', 'NO_RAW_OPEN_IMPORT'],
        why: 'the completeness test reads every export of the library (import *)' },
    ],
  }),
  // Gallery sections export their section object beside the sample components: fast refresh of the gallery is not
  // needed (a showcase, reloaded whole).
  { files: ['src/gallery/sections/*.tsx'], rules: { 'react-refresh/only-export-components': 'off' } },
])
