// Messages (DECISIONS row 54): the server exports one catalog per locale (`export-messages`, a later step). Until
// then the app hands its English catalog to <MessagesProvider>; an unknown key shows a readable fallback (the last
// key segment), never the raw key.
import { createContext, useContext, type ReactNode } from 'react'

export type Messages = Readonly<Record<string, string>>
const Ctx = createContext<Messages>({})

export function MessagesProvider({ messages, children }: { messages: Messages; children: ReactNode }) {
  return <Ctx.Provider value={messages}>{children}</Ctx.Provider>
}

export function fallbackLabel(key: string): string {
  const last = key.split('.').pop() ?? key
  const words = last.replace(/([a-z])([A-Z])/g, '$1 $2').replace(/_/g, ' ').toLowerCase()
  return words.charAt(0).toUpperCase() + words.slice(1)
}

export function useT(): (key: string, params?: Readonly<Record<string, string | number>>) => string {
  const messages = useContext(Ctx)
  return (key, params) => {
    let text = messages[key] ?? fallbackLabel(key)
    for (const [k, v] of Object.entries(params ?? {})) text = text.replaceAll(`{${k}}`, String(v))
    return text
  }
}
