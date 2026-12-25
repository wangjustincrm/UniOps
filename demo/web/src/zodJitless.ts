// The page's policy allows no eval (base-ui pageHeaders): zod would try new Function() once to see whether it may
// compile its checks, and the browser reports the refusal on every page. It runs the same checks without. Imported
// first in main.tsx: before any module builds or parses a schema.
import { z } from 'zod'

z.config({ jitless: true })
