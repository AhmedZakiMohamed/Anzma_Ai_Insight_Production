import type { Scope } from '@/api/normalize'

export const sameSet = (a: string[], b: string[]) => a.length === b.length && new Set([...a, ...b]).size === a.length
const key = (s: Scope) => `${s.building ?? '*'}|${s.system ?? '*'}`
export const sameScopes = (a: Scope[], b: Scope[]) => sameSet(a.map(key), b.map(key))
export const sameNumbers = (a: number[], b: number[]) => sameSet(a.map(String), b.map(String))
