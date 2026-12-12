import { useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { Input } from '../ui/input'
import { SkillSearch } from './skill-search'

interface Props {
  readonly profile: string
  readonly fromLink?: boolean
  readonly identifier: string
  readonly close: () => void
  readonly refresh: () => Promise<void>
}

/** Inspect the actual package and every shipped file name. The server rechecks the digest
 * before publishing it, including for upstream skills that can change between requests. */
export const SkillOfferDialog = ({ profile, identifier, close, refresh, fromLink = false }: Props) => {
  const { t, backends } = useServices()
  const read = useMemo(
    () =>
      createResource(async id => (await backends.client(profile)).call('skills.preview', { identifier: id })),
    [profile, backends],
  )
  const state = useStore(read.state)
  const [selected, select] = useState(identifier)
  const [requested, request] = useState(!fromLink)
  const [consent, setConsent] = useState(false)
  const [category, setCategory] = useState('')
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState('')
  const preview = selected && selected === state.scope ? state.value : null
  const blocked = preview && preview.trust !== 'builtin' && preview.verdict === 'dangerous'
  const review = preview?.trust === 'community' && preview.verdict === 'caution'
  const busy = pending || state.status === 'loading'
  useEffect(() => {
    if (identifier && requested) void read.load(identifier)
  }, [identifier, read, requested])
  const inspect = (id: string) => {
    setFailure('')
    setConsent(false)
    select(id)
    if (id) void read.load(id)
    else setCategory('')
  }
  const install = async () => {
    if (!preview || busy || blocked || (review && !consent) || state.status !== 'ready') return
    setPending(true)
    setFailure('')
    try {
      const client = await backends.client(profile)
      await client.call('skills.install', {
        identifier: preview.identifier,
        revision: preview.revision,
        category: category.trim(),
        ...(review && consent ? { force: true } : {}),
      })
      await refresh()
      close()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
    } finally {
      setPending(false)
    }
  }
  const issue =
    state.status === 'failed'
      ? state.error instanceof Error
        ? state.error.message
        : t.t('skills.hub.previewFailed')
      : failure
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
    >
      <DialogContent closeLabel={pending ? null : t.t('common.close')} className="max-w-[min(92vw,46rem)]">
        <DialogTitle>
          {preview?.name || t.t(selected ? 'skills.hub.preview' : 'skills.hub.searchPlaceholder')}
        </DialogTitle>
        <DialogDescription className="wrap-anywhere">
          {backends.connection} · {profile} · {preview?.identifier || selected || 'SKILL.md'}
          {preview?.upstream && <> · {preview.upstream}</>}
          {preview && <> · {preview.trust}</>}
        </DialogDescription>
        {!requested && (
          <>
            <p className="text-sm">{t.t('skillDeepLink.installDescription')}</p>
            <Button onClick={() => request(true)}>{t.t('skills.hub.preview')}</Button>
          </>
        )}
        {!identifier && (
          <div hidden={!!selected}>
            <SkillSearch profile={profile} inspect={inspect} />
          </div>
        )}
        {!identifier && selected && (
          <Button
            variant="ghost"
            className="justify-self-start"
            disabled={pending}
            onClick={() => inspect('')}
          >
            {t.t('common.back')}
          </Button>
        )}
        {selected && issue && (
          <div role="alert" className="cap-error">
            {issue}{' '}
            <Button variant="textStrong" disabled={busy} onClick={() => inspect(selected)}>
              {t.t('common.retry')}
            </Button>
          </div>
        )}
        {selected && state.status === 'loading' && <p role="status">{t.t('common.loading')}</p>}
        {preview && state.status === 'ready' && (
          <>
            <div className="flex items-end gap-3">
              <label className="grid grow gap-1 text-xs">
                {t.t('catalog.category')}
                <Input
                  name="category"
                  value={category}
                  onChange={e => setCategory(e.currentTarget.value)}
                  placeholder={
                    preview.identifier.startsWith('official/')
                      ? preview.identifier.split('/').slice(1, -1).join('/')
                      : ''
                  }
                />
              </label>
              <Button
                disabled={busy || !!blocked || (review && !consent)}
                loading={pending}
                onClick={() => void install()}
              >
                {t.t(pending ? 'skills.hub.installing' : 'skills.hub.install')}
              </Button>
            </div>
            <div className="grid gap-2 text-xs select-text wrap-anywhere">
              <details>
                <summary>
                  {t.t('skills.hub.files')} · {preview.files.length}
                </summary>
                <ul>
                  {preview.files.map(path => (
                    <li key={path}>
                      <code>{path}</code>
                    </li>
                  ))}
                </ul>
              </details>
              <details open={preview.verdict !== 'safe'}>
                <summary>
                  {t.t('skills.hub.scan')} · {preview.verdict} ·{' '}
                  {t.t('skills.hub.findings', { count: preview.findings.length })}
                </summary>
                {preview.findings.map((finding, i) => (
                  <p key={i}>{finding}</p>
                ))}
              </details>
              {review && (
                <label className="flex items-center gap-2">
                  <input
                    type="checkbox"
                    checked={consent}
                    disabled={busy}
                    onChange={event => setConsent(event.currentTarget.checked)}
                  />
                  I reviewed the scan and trust this community skill.
                </label>
              )}
              {blocked && (
                <p role="alert" className="cap-error">
                  {t.t('skills.hub.policyBlock')}
                </p>
              )}
            </div>
            {/* Show every instruction as written, without loading remote images or rendering HTML. */}
            <pre className="cap-doc whitespace-pre-wrap text-xs">{preview.content}</pre>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
