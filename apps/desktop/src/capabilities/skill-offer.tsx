import { useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { Markdown } from '../conversation/markdown'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import { Input } from '../ui/input'

interface Props {
  readonly profile: string
  readonly identifier: string
  readonly close: () => void
  readonly refresh: () => Promise<void>
}

/** Inspect the actual package and every shipped file name. The server rechecks the digest
 * before publishing it, including for upstream skills that can change between requests. */
export const SkillOfferDialog = ({ profile, identifier, close, refresh }: Props) => {
  const { t, backends } = useServices()
  const read = useMemo(
    () =>
      createResource(async id => (await backends.client(profile)).call('skills.preview', { identifier: id })),
    [profile, backends],
  )
  const state = useStore(read.state)
  const [input, setInput] = useState(identifier)
  const [category, setCategory] = useState('')
  const [pending, setPending] = useState(false)
  const [failure, setFailure] = useState('')
  const preview = state.value
  const busy = pending || state.status === 'loading'
  useEffect(() => {
    if (identifier) void read.load(identifier)
  }, [identifier, read])
  const inspect = () => {
    setFailure('')
    void read.load(input.trim())
  }
  const install = async () => {
    if (!preview || busy || state.status !== 'ready') return
    setPending(true)
    setFailure('')
    try {
      const client = await backends.client(profile)
      await client.call('skills.install', {
        identifier: preview.identifier,
        revision: preview.revision,
        category: category.trim(),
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
  const blocked =
    preview &&
    (preview.upstream || !preview.identifier.startsWith('official/')) &&
    preview.verdict === 'dangerous'
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
    >
      <DialogContent closeLabel={pending ? null : t.t('common.close')} className="max-w-[min(92vw,46rem)]">
        <DialogTitle>{preview?.name || t.t('skills.hub.preview')}</DialogTitle>
        <DialogDescription className="wrap-anywhere">
          {profile} · {preview?.identifier || identifier || 'SKILL.md'}
          {preview?.upstream && <> · {preview.upstream}</>}
        </DialogDescription>
        {!identifier && !preview && (
          <form
            className="grid gap-2"
            onSubmit={event => {
              event.preventDefault()
              inspect()
            }}
          >
            <label className="grid gap-1 text-xs">
              {t.t('catalog.source')}
              <Input
                name="identifier"
                value={input}
                required
                disabled={busy}
                onChange={e => setInput(e.currentTarget.value)}
                placeholder="https://example.org/SKILL.md"
              />
            </label>
            <Button type="submit" disabled={busy || !input.trim()}>
              {t.t('skills.hub.preview')}
            </Button>
          </form>
        )}
        {issue && (
          <div role="alert" className="cap-error">
            {issue}{' '}
            <Button variant="textStrong" disabled={busy} onClick={inspect}>
              {t.t('common.retry')}
            </Button>
          </div>
        )}
        {state.status === 'loading' && <p role="status">{t.t('common.loading')}</p>}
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
              <Button disabled={busy || !!blocked} loading={pending} onClick={() => void install()}>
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
              {blocked && (
                <p role="alert" className="cap-error">
                  {t.t('skills.hub.policyBlock')}
                </p>
              )}
            </div>
            <div className="cap-doc">
              <Markdown live={false} text={preview.content} />
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
