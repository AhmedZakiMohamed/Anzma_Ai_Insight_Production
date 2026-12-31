import { useMutation } from '@tanstack/react-query'
import { useState, type FormEvent } from 'react'
import { request } from '@/api/client'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { PageHeader } from '@/components/ui/PageHeader'
import { Textarea } from '@/components/ui/textarea'
import { t } from '@/lib/i18n'

const EMPTY = { kind: 'question', subject: '', message: '', date: '' }

export function AskAnzmaPage() {
  const [form, setForm] = useState(EMPTY)
  const set = (patch: Partial<typeof EMPTY>) => setForm((f) => ({ ...f, ...patch }))
  const send = useMutation({
    mutationFn: () => request('/support/ask', {
      method: 'POST',
      body: {
        kind: form.kind, subject: form.subject.trim(), message: form.message.trim(),
        ...(form.kind === 'visit' && form.date ? { visit_date: form.date } : {}),
      },
    }),
    onSuccess: () => setForm(EMPTY),
  })
  const submit = (e: FormEvent) => { e.preventDefault(); send.mutate() }

  return (
    <form onSubmit={submit} className="max-w-xl space-y-4">
      <PageHeader title={t('page.support.title')} mockModule="tickets" />
      <p className="text-muted">{t('support.intro')}</p>
      <fieldset className="flex gap-4">
        <legend className="sr-only">{t('support.kind')}</legend>
        {(['question', 'visit'] as const).map((kind) => (
          <label key={kind} className="flex items-center gap-2">
            <input type="radio" name="kind" checked={form.kind === kind} onChange={() => set({ kind })} />
            {t(`support.kind.${kind}`)}
          </label>
        ))}
      </fieldset>
      <div className="space-y-1">
        <Label htmlFor="ask-subject">{t('support.subject')}</Label>
        <Input id="ask-subject" required minLength={3} maxLength={150} value={form.subject}
          onChange={(e) => set({ subject: e.target.value })} />
      </div>
      {form.kind === 'visit' && (
        <div className="space-y-1">
          <Label htmlFor="ask-date">{t('support.date')}</Label>
          <Input id="ask-date" type="date" value={form.date} onChange={(e) => set({ date: e.target.value })} />
        </div>
      )}
      <div className="space-y-1">
        <Label htmlFor="ask-message">{t('support.message')}</Label>
        <Textarea id="ask-message" required minLength={3} maxLength={4000} rows={6} value={form.message}
          onChange={(e) => set({ message: e.target.value })} />
      </div>
      <Button type="submit" disabled={send.isPending}>{t('support.send')}</Button>
      <p role="status">{send.isSuccess ? t('support.sent') : ''}</p>
      {send.isError && <p role="alert" className="text-destructive">{t('support.failed')}</p>}
    </form>
  )
}
