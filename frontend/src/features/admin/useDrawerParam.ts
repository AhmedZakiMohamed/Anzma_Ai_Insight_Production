import { useCallback } from 'react'
import { useSearchParams } from 'react-router'

/** Drawer state in the URL (?name=ID). Opening pushes history so Back closes it; closing replaces. Junk values read as closed. */
export function useDrawerParam(name: string) {
  const [params, setParams] = useSearchParams()
  const n = Number(params.get(name))
  const id = Number.isInteger(n) && n > 0 ? n : undefined
  const open = useCallback((next: number | null) => {
    setParams((prev) => {
      const p = new URLSearchParams(prev)
      if (next === null) p.delete(name)
      else p.set(name, String(next))
      return p
    }, { replace: next === null })
  }, [name, setParams])
  return [id, open] as const
}
