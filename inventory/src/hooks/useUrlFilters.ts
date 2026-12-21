// Filters live in the URL (INV-004, ISS-0409), so a copied link shows the same
// rows and the tab shell restores them. An absent parameter is the default.
import { useCallback, useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { useDebounced } from '@/pages/nc/useDebounced'

/** The URL's parameters and a setter for several at once; '' removes one. */
export function useUrlParams(): [URLSearchParams, (changes: Record<string, string>) => void] {
  const [searchParams, setSearchParams] = useSearchParams()
  const setParams = useCallback((changes: Record<string, string>) => {
    const next = new URLSearchParams(searchParams)
    for (const [key, value] of Object.entries(changes)) {
      if (value) next.set(key, value)
      else next.delete(key)
    }
    // replace, not push: filter changes should not fill the back stack.
    setSearchParams(next, { replace: true })
  }, [searchParams, setSearchParams])
  return [searchParams, setParams]
}

/** The search box kept in `?q=`: `input` is what is typed, `search` the
 *  debounced text the server is asked for. */
export function useUrlSearch(): { input: string; setInput: (value: string) => void; search: string } {
  const [searchParams, setParams] = useUrlParams()
  const inUrl = searchParams.get('q') ?? ''
  const [input, setInput] = useState(inUrl)
  const typed = input.trim()
  const search = useDebounced(typed)

  // The address changed by itself (a link opened in this tab): show its
  // search. A change that matches `search` is our own, written below.
  const [seen, setSeen] = useState(inUrl)
  if (seen !== inUrl) {
    setSeen(inUrl)
    if (inUrl !== search) setInput(inUrl)
  }

  useEffect(() => {
    // Nothing to write, or still typing: only the settled text goes to the URL.
    if (search === inUrl || search !== typed) return
    setParams({ q: search })
  }, [search, typed, inUrl, setParams])

  return { input, setInput, search }
}
