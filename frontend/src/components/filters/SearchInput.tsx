import { Search } from 'lucide-react'
import { useEffect, useState } from 'react'
import { Input } from '@/components/ui/input'

/** Search box that keeps what the user types locally and writes to the URL after a short pause (server-side filter). */
export function SearchInput({ value, onChange, label, placeholder, delay = 350 }: {
  value: string
  onChange: (v: string) => void
  label: string
  placeholder: string
  delay?: number
}) {
  const [text, setText] = useState(value)
  const [seen, setSeen] = useState(value)
  // Follow the URL when it changes elsewhere (Clear filters, a link that sets the search).
  if (seen !== value) {
    setSeen(value)
    setText(value)
  }
  useEffect(() => {
    if (text.trim() === value) return
    const id = setTimeout(() => onChange(text.trim()), delay)
    return () => clearTimeout(id)
  }, [text, value, onChange, delay])

  return (
    <div className="relative">
      <Search className="pointer-events-none absolute inset-y-0 start-2.5 my-auto size-3.5 text-muted" aria-hidden />
      <Input
        type="search"
        value={text}
        onChange={(e) => setText(e.target.value)}
        aria-label={label}
        placeholder={placeholder}
        className="h-8 w-64 ps-8 text-sm"
      />
    </div>
  )
}
