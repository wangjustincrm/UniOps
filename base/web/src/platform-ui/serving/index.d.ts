// Types of the page headers (index.js): plain JavaScript so a vite.config.ts loads it without a build.

export interface PageHeaderOptions {
  /** Origins besides the page's own that may frame it (https://portal.example.com). */
  frameAncestors?: string[]
  /** Origins besides the page's own it may fetch from (an API on another origin). */
  connect?: string[]
  /** The dev server: the React refresh preamble (an inline script) and hot reload's websocket. */
  dev?: boolean
}

export function contentSecurityPolicy(options?: PageHeaderOptions): string
export function pageHeaders(options?: PageHeaderOptions): Record<string, string>
