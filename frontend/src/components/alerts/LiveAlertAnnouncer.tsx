import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router'
import { toast } from 'sonner'
import { useLiveAlerts } from '@/api/hooks/useLiveAlerts'
import type { Alert } from '@/api/normalize'
import { t, tf } from '@/lib/i18n'

const FLUSH_MS = 200
const MAX_INDIVIDUAL = 3

/** Announces new critical alerts: an assertive aria-live message plus a toast that opens the alert. */
export function LiveAlertAnnouncer() {
  const { subscribe } = useLiveAlerts()
  const navigate = useNavigate()
  const [message, setMessage] = useState('')

  useEffect(() => {
    let buffer: Alert[] = []
    let timer: ReturnType<typeof setTimeout> | undefined
    // Keep other params (filters, paging) when the alerts screen is already open.
    const open = (params: Record<string, string>) => {
      const sp = new URLSearchParams(window.location.pathname.endsWith('/alerts') ? window.location.search : '')
      for (const [k, v] of Object.entries(params)) sp.set(k, v)
      void navigate(`/alerts?${sp.toString()}`)
    }
    const flush = () => {
      const batch = buffer
      buffer = []
      if (batch.length > MAX_INDIVIDUAL) {
        const text = tf('alerts.live.criticalMany', { n: batch.length })
        setMessage(text)
        toast.error(text, {
          duration: 15_000,
          action: { label: t('alerts.live.viewAll'), onClick: () => open({ severity: 'critical' }) },
        })
        return
      }
      const texts = batch.map((a) => tf('alerts.live.critical', { title: a.title, asset: a.assetName }))
      setMessage(texts.join('. '))
      batch.forEach((a, i) =>
        toast.error(texts[i], {
          id: `alert-${a.id}`,
          duration: 15_000,
          action: { label: t('alerts.live.view'), onClick: () => open({ alert: String(a.id) }) },
        }),
      )
    }
    const off = subscribe((a) => {
      if (a.severity !== 'critical') return
      buffer.push(a)
      clearTimeout(timer)
      timer = setTimeout(flush, FLUSH_MS)
    })
    return () => {
      off()
      clearTimeout(timer)
    }
  }, [subscribe, navigate])

  return <div aria-live="assertive" aria-atomic="true" className="sr-only">{message}</div>
}
