// Types for importing the generator in tests (scripts/generate-proxy.mjs).
export declare class CodegenError extends Error {
  readonly code: string
}
export declare function generate(document: unknown): Record<string, string>
