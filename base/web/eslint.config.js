import js from '@eslint/js'
import globals from 'globals'
import reactHooks from 'eslint-plugin-react-hooks'
import reactRefresh from 'eslint-plugin-react-refresh'
import tseslint from 'typescript-eslint'
import { defineConfig, globalIgnores } from 'eslint/config'
import { guardrails } from './src/platform-ui/eslint/index.js'

// The library's own lint: the same base set as the demo (demo/web/eslint.config.js), and the guardrails for a
// library kept inside its tree (the `library` option, as an app with an in-app library uses it): it never imports
// business code, its layers import one way (primitives never patterns or resource; resource never patterns or
// primitives), and outside the primitives it renders no raw control.
export default defineConfig([
  globalIgnores(['dist']),
  {
    files: ['**/*.{ts,tsx}'],
    extends: [js.configs.recommended, tseslint.configs.recommended, reactHooks.configs.flat.recommended, reactRefresh.configs.vite],
    languageOptions: { globals: globals.browser },
  },
  ...guardrails({ ui: '@/platform-ui', library: { dir: 'src/platform-ui', alias: '@/platform-ui' } }),
  // The library is not an app: nothing here is hot-reloaded on its own (an app reloads it whole, from its package), so
  // the fast-refresh boundary rule — a component file exporting only components — has nothing to protect. Its files
  // keep a component beside the constants and helpers that belong to it. The apps (demo/web) keep the rule on.
  { files: ['src/platform-ui/**/*.{ts,tsx}'], rules: { 'react-refresh/only-export-components': 'off' } },
])
