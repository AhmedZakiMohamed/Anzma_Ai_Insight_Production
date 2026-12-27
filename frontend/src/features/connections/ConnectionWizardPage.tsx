import { ArrowLeft, ArrowRight, Check, Info, Save } from 'lucide-react'
import { useMemo, useState } from 'react'
import { Link, useParams } from 'react-router'
import { useDashboardFilters } from '@/api/hooks/useDashboard'
import { useConnection, useConnectionProfiles, useCreateConnection, useUpdateConnection } from '@/api/hooks/useBmsConnections'
import { usePermissions } from '@/api/hooks/usePermissions'
import type { BmsConnection, ConnectionProfile, ProfilesResponse } from '@/api/models/bmsConnections'
import { ErrorState, ForbiddenState, LoadingSkeleton } from '@/components/states'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Label } from '@/components/ui/label'
import { isForbidden } from '@/api/errors'
import { t, tf, type MessageKey } from '@/lib/i18n'
import { cn } from '@/lib/utils'
import { fieldsOf, firstInvalidStep, initialValues, STEPS, stepErrors, toPayload, validate, type Errors, type Step, type Values } from './connectionLogic'
import { FieldInput } from './FieldInput'
import { TestPanel } from './TestPanel'

const STEP_LABEL: Record<Step, MessageKey> = { connector: 'conn.step.connector', identity: 'conn.step.identity', connection: 'conn.step.connection', security: 'conn.step.security', review: 'conn.step.review' }
const NO_BUILDING = ''

/** Guided connection setup: connector, identity, destination, authentication and TLS, review, then Save and Test. Nothing here discovers, classifies or maps. */
export function ConnectionWizardPage() {
  const { id } = useParams()
  const profiles = useConnectionProfiles()
  const existing = useConnection(id)
  const { can, denyReason } = usePermissions()
  if (profiles.isPending || (!!id && existing.isPending)) return <LoadingSkeleton />
  if (profiles.isError) return isForbidden(profiles.error) ? <ForbiddenState /> : <ErrorState error={profiles.error} onRetry={() => void profiles.refetch()} />
  if (id && existing.isError) return <ErrorState error={existing.error} onRetry={() => void existing.refetch()} />
  if (!can('sources.manage')) return <ForbiddenState message={denyReason('sources.manage')} />
  // Keyed, so a different connection starts from its own saved values (no effect needed to copy them in).
  return <WizardForm key={id ?? 'new'} conn={existing.data} catalogue={profiles.data} />
}

function WizardForm({ conn, catalogue }: { conn: BmsConnection | undefined; catalogue: ProfilesResponse }) {
  const editing = !!conn
  const id = conn?.connection_id
  const buildings = useDashboardFilters().data?.buildings ?? []
  const create = useCreateConnection()
  const update = useUpdateConnection()

  const [step, setStep] = useState<Step>(editing ? 'identity' : 'connector')
  const [profileId, setProfileId] = useState<string | null>(conn?.profile_id ?? null)
  const [name, setName] = useState(conn?.name ?? '')
  const [vendor, setVendor] = useState(conn?.vendor ?? '')
  const [model, setModel] = useState(conn?.product_model ?? '')
  const [building, setBuilding] = useState(conn?.building_code ?? NO_BUILDING)
  const [values, setValues] = useState<Values>({ ...(conn?.values ?? {}) })     // never any secret: the server does not send one
  const [touched, setTouched] = useState(false)
  const [saved, setSaved] = useState<BmsConnection | null>(null)

  const profile: ConnectionProfile | undefined = catalogue.items.find((p) => p.profile_id === profileId)
  const hasSecret = !!conn && Object.values(conn.secrets).some(Boolean)
  const errors: Errors = useMemo(() => {
    const e: Errors = profile ? validate(profile, values, { editing, hasSecret }) : {}
    if (!name.trim() || name.length > 120) e.name = 'name'
    return e
  }, [profile, values, editing, hasSecret, name])
  const serverFields = (create.error ?? update.error)?.fields ?? {}
  const pending = create.isPending || update.isPending


  const setValue = (n: string, v: string | number | boolean) => setValues((cur) => ({ ...cur, [n]: v }))
  const pick = (p: ConnectionProfile) => { setProfileId(p.profile_id); setValues(initialValues(p)); setVendor(p.vendor ?? ''); setModel(p.product ?? '') }
  const idx = STEPS.indexOf(step)
  const identityErr = errors.name
  const stepHasErrors = (s: Step) => (s === 'identity' ? !!identityErr : !!profile && Object.keys(stepErrors(profile, s, errors, values)).length > 0)
  const canAdvance = step === 'connector' ? !!profile : true
  const next = () => {
    setTouched(true)
    if (!canAdvance || stepHasErrors(step)) return
    setTouched(false); setStep(STEPS[idx + 1])
  }
  const back = () => { setTouched(false); setStep(STEPS[idx - 1]) }

  const save = () => {
    if (!profile) return
    const bad = identityErr ? 'identity' : firstInvalidStep(profile, errors, values)
    if (bad) { setTouched(true); setStep(bad); return }
    const body = { name: name.trim(), vendor: vendor.trim() || null, product_model: model.trim() || null, building_code: building || null, values: toPayload(profile, values) }
    const done = (c: BmsConnection | { deleted: boolean }) => { if ('connection_id' in c) { setSaved(c); setValues((v) => ({ ...v, password: '' })) } }
    const failed = () => setTouched(true)
    if (editing && id) update.mutate({ id, body: { ...body, config_version: conn?.config_version } }, { onSuccess: done, onError: failed })
    else create.mutate({ ...body, profile_id: profile.profile_id }, { onSuccess: done, onError: failed })
  }

  const showErr = (n: string) => (touched ? errors[n] : undefined)
  const fieldsHere = profile ? fieldsOf(profile, step, values) : []

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <div>
        <h1 className="text-xl font-semibold">{editing ? tf('conn.wizard.editTitle', { name: conn?.name ?? '' }) : t('conn.wizard.title')}</h1>
        <p className="text-sm text-muted">{t('conn.wizard.subtitle')}</p>
      </div>

      <ol className="flex flex-wrap gap-x-4 gap-y-2 text-sm" aria-label={t('conn.wizard.progress')}>
        {STEPS.map((s, i) => (
          <li key={s} aria-current={s === step ? 'step' : undefined} className={cn('flex items-center gap-2', s === step ? 'font-semibold text-text' : 'text-muted')}>
            <span className={cn('flex size-5 items-center justify-center rounded-full border text-xs', i < idx || saved ? 'border-primary bg-primary text-primary-fg' : s === step ? 'border-primary text-primary' : 'border-border')}>
              {i < idx || (saved && s === 'review') ? <Check className="size-3" aria-hidden /> : i + 1}
            </span>
            {t(STEP_LABEL[s])}
          </li>
        ))}
      </ol>

      <div className="space-y-4 rounded-lg border border-border bg-surface p-4 sm:p-6">
        {!catalogue.runtime_configured && <p role="status" className="flex items-start gap-2 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning"><Info className="mt-0.5 size-4 shrink-0" aria-hidden />{t('conn.warn.runtime')}</p>}
        {!catalogue.secret_storage_configured && profile?.fields.some((f) => f.secret) && <p role="status" className="flex items-start gap-2 rounded-md border border-warning bg-warning-bg p-3 text-sm text-warning"><Info className="mt-0.5 size-4 shrink-0" aria-hidden />{t('conn.warn.secrets')}</p>}

        {step === 'connector' && (
          <fieldset className="space-y-3" disabled={editing}>
            <legend className="text-base font-semibold">{t('conn.step.connector.title')}</legend>
            <p className="text-sm text-muted">{t('conn.step.connector.body')}</p>
            <div className="grid gap-3 sm:grid-cols-2">
              {catalogue.items.map((p) => (
                <label key={p.profile_id} className={cn('flex cursor-pointer flex-col gap-2 rounded-md border p-3 text-sm has-[:focus-visible]:outline-2 has-[:focus-visible]:outline-primary', profileId === p.profile_id ? 'border-primary bg-primary/10 ring-1 ring-primary' : 'border-border hover:bg-surface-2')}>
                  <span className="flex items-start gap-2">
                    <input type="radio" name="profile" className="mt-1 accent-primary" checked={profileId === p.profile_id} onChange={() => pick(p)} />
                    <span className="min-w-0"><span className="block font-semibold">{p.title}</span><span className="block text-xs text-muted">{p.protocol}</span></span>
                  </span>
                  <span className="inline-flex w-fit rounded-full border border-border px-2 py-0.5 text-xs text-muted">{p.vendor_support === 'vendor-specific' ? t('conn.support.vendor') : t('conn.support.protocol')}</span>
                  <span className="text-xs text-muted">{p.summary}</span>
                </label>
              ))}
            </div>
            {profile && (
              <div className="space-y-2 rounded-md bg-surface-2 p-3 text-xs">
                <p><span className="font-semibold">{t('conn.profile.auth')}:</span> {profile.authentication.join('; ')}</p>
                <div><p className="font-semibold">{t('conn.profile.limits')}</p><ul className="ms-4 list-disc space-y-0.5 text-muted">{profile.limitations.map((l) => <li key={l}>{l}</li>)}</ul></div>
              </div>
            )}
            {touched && !profile && <p role="alert" className="text-xs text-critical">{t('conn.reason.required')}</p>}
          </fieldset>
        )}

        {step === 'identity' && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold">{t('conn.step.identity.title')}</h2>
            <div className="space-y-1">
              <Label htmlFor="conn-name">{t('conn.field.name')}<span className="text-critical" aria-hidden> *</span></Label>
              <Input id="conn-name" value={name} maxLength={120} onChange={(e) => setName(e.target.value)} aria-invalid={touched && identityErr ? true : undefined} aria-required />
              {(touched && identityErr) || serverFields.name ? <p role="alert" className="text-xs text-critical">{serverFields.name ?? t('conn.reason.name')}</p> : <p className="text-xs text-muted">{t('conn.field.name.help')}</p>}
            </div>
            <div className="grid gap-4 sm:grid-cols-2">
              <div className="space-y-1">
                <Label htmlFor="conn-vendor">{t('conn.field.vendor')}</Label>
                <Input id="conn-vendor" value={vendor} maxLength={120} onChange={(e) => setVendor(e.target.value)} readOnly={profile?.vendor_support === 'vendor-specific'} />
                <p className="text-xs text-muted">{profile?.vendor_support === 'vendor-specific' ? t('conn.field.vendor.fixed') : t('conn.field.vendor.help')}</p>
              </div>
              <div className="space-y-1">
                <Label htmlFor="conn-model">{t('conn.field.model')}</Label>
                <Input id="conn-model" value={model} maxLength={120} onChange={(e) => setModel(e.target.value)} />
                <p className="text-xs text-muted">{t('conn.field.model.help')}</p>
              </div>
            </div>
            <div className="space-y-1">
              <Label htmlFor="conn-building">{t('conn.field.building')}</Label>
              <select id="conn-building" value={building} onChange={(e) => setBuilding(e.target.value)} className="h-9 w-full rounded-md border border-input bg-transparent px-3 text-sm">
                <option value={NO_BUILDING}>{t('conn.field.building.none')}</option>
                {buildings.map((b) => <option key={b.code} value={b.code}>{b.name || b.code}</option>)}
              </select>
              {serverFields.building_code && <p role="alert" className="text-xs text-critical">{serverFields.building_code}</p>}
            </div>
          </div>
        )}

        {(step === 'connection' || step === 'security') && profile && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold">{t(step === 'connection' ? 'conn.step.connection.title' : 'conn.step.security.title')}</h2>
            {step === 'connection' && Object.keys(profile.fixed).length > 0 && (
              <dl className="grid gap-1 rounded-md bg-surface-2 p-3 text-xs sm:grid-cols-[auto_1fr] sm:gap-x-4">
                {Object.entries(profile.fixed).map(([k, v]) => <div key={k} className="contents"><dt className="font-semibold">{k === 'endpoint' ? t('conn.fixed.endpoint') : t('conn.fixed.auth')}</dt><dd className="font-mono" dir="ltr">{v}</dd></div>)}
              </dl>
            )}
            {step === 'security' && <p className="text-sm text-muted">{t('conn.tls.note')}</p>}
            {fieldsHere.map((f) => (
              <FieldInput key={f.name} field={f} value={values[f.name]} onChange={(v) => setValue(f.name, v)} error={showErr(f.name)} serverError={serverFields[f.name]} savedSecret={f.secret && hasSecret} />
            ))}
            {fieldsHere.length === 0 && <p className="text-sm text-muted">{t('conn.step.nofields')}</p>}
          </div>
        )}

        {step === 'review' && profile && (
          <div className="space-y-4">
            <h2 className="text-base font-semibold">{t('conn.step.review.title')}</h2>
            <dl className="grid gap-x-4 gap-y-2 text-sm sm:grid-cols-[auto_1fr]">
              <dt className="text-muted">{t('conn.review.connector')}</dt><dd>{profile.title}</dd>
              <dt className="text-muted">{t('conn.field.name')}</dt><dd>{name}</dd>
              {vendor && <><dt className="text-muted">{t('conn.field.vendor')}</dt><dd>{vendor}</dd></>}
              {model && <><dt className="text-muted">{t('conn.field.model')}</dt><dd>{model}</dd></>}
              <dt className="text-muted">{t('conn.field.building')}</dt><dd>{building ? (buildings.find((b) => b.code === building)?.name ?? building) : t('conn.field.building.none')}</dd>
              {(['connection', 'advanced', 'authentication', 'security'] as const).flatMap((g) => profile.fields.filter((f) => f.group === g && !f.secret && values[f.name] !== undefined && values[f.name] !== '')).map((f) => (
                <div key={f.name} className="contents"><dt className="text-muted">{f.label}</dt><dd className="break-all" dir="ltr">{typeof values[f.name] === 'boolean' ? (values[f.name] ? t('common.yes') : t('common.no')) : String(values[f.name])}</dd></div>
              ))}
              {profile.fields.filter((f) => f.secret).map((f) => (
                <div key={f.name} className="contents"><dt className="text-muted">{f.label}</dt><dd>{values[f.name] ? t('conn.review.secretNew') : hasSecret ? t('conn.review.secretKept') : t('conn.review.secretNone')}</dd></div>
              ))}
            </dl>
            <p className="text-xs text-muted">{t('conn.review.secretNote')}</p>
            {Object.keys(serverFields).length > 0 && <p role="alert" className="text-sm text-critical">{Object.values(serverFields).join(' ')}</p>}
            {saved ? (
              <div className="space-y-4">
                <p role="status" className="flex items-center gap-2 text-sm text-ok"><Check className="size-4" aria-hidden />{t('conn.done.saved')}</p>
                <SavedTest id={saved.connection_id} />
              </div>
            ) : (
              <div className="rounded-md bg-surface-2 p-3 text-sm text-muted">{t('conn.review.saveFirst')}</div>
            )}
          </div>
        )}

        <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border pt-4">
          <Button variant="ghost" asChild><Link to={saved ? `/connections/${saved.connection_id}` : id ? `/connections/${id}` : '/connections'}>{saved ? t('conn.wizard.finish') : t('conn.wizard.cancel')}</Link></Button>
          <div className="flex gap-2">
            {idx > 0 && !saved && !(editing && step === 'identity') && <Button variant="outline" onClick={back} disabled={pending}><ArrowLeft className="rtl:rotate-180" aria-hidden />{t('conn.wizard.back')}</Button>}
            {step !== 'review' && <Button onClick={next}>{t('conn.wizard.next')}<ArrowRight className="rtl:rotate-180" aria-hidden /></Button>}
            {step === 'review' && !saved && <Button onClick={save} disabled={pending || !profile}><Save aria-hidden />{pending ? t('conn.wizard.saving') : t('conn.wizard.save')}</Button>}
          </div>
        </div>
      </div>
    </div>
  )
}

function SavedTest({ id }: { id: string }) {
  const q = useConnection(id)
  if (q.isPending) return <LoadingSkeleton />
  if (q.isError) return <ErrorState error={q.error} onRetry={() => void q.refetch()} />
  return <TestPanel connection={q.data} />
}
