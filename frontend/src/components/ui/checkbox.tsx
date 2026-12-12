import { useEffect, useRef, type ComponentProps } from 'react'
import { cn } from '@/lib/utils'

/** Native checkbox (keeps keyboard and screen-reader behavior) tinted with the primary token. Supports the mixed state. */
export function Checkbox({ indeterminate, className, ...props }: Omit<ComponentProps<'input'>, 'type'> & { indeterminate?: boolean }) {
  const ref = useRef<HTMLInputElement>(null)
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = !!indeterminate
  }, [indeterminate])
  return <input ref={ref} type="checkbox" className={cn('size-4 shrink-0 cursor-pointer accent-primary disabled:cursor-not-allowed disabled:opacity-50', className)} {...props} />
}
