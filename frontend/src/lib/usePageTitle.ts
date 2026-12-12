import { useEffect } from 'react'
import { t } from '@/lib/i18n'

/** Sets the document title and moves focus to the page heading on mount (route change). */
export function usePageTitle(title: string, headingId = 'page-title') {
  useEffect(() => {
    const prev = document.title
    document.title = `${title} · ${t('app.name')}`
    document.getElementById(headingId)?.focus()
    return () => { document.title = prev }
  }, [title, headingId])
}
