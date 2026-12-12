import type { SkillUpdate } from '@hermes/wire'
import { useEffect, useMemo, useState } from 'react'

import { useServices } from '../app/services'
import { createResource } from '../core/latest'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'

interface Props {
  readonly profile: string
  readonly close: () => void
  readonly refresh: () => Promise<void>
}

const blocked = ({ trust, verdict }: SkillUpdate) =>
  (trust !== 'builtin' && verdict === 'dangerous') || (trust === 'community' && verdict === 'caution')

/** The backend binds every approval to the installed folder and the proposed package.
 * A bulk update leaves locally edited skills for individual review. */
export const SkillUpdatesDialog = ({ profile, close, refresh }: Props) => {
  const { backends, t } = useServices()
  const read = useMemo(
    () => createResource(async owner => (await backends.client(owner)).call('skills.updates')),
    [backends],
  )
  const state = useStore(read.state)
  const [pending, setPending] = useState(false)
  const [completed, setCompleted] = useState(new Map<string, string>())
  const [failure, setFailure] = useState('')
  const [approved, setApproved] = useState('')
  useEffect(() => {
    void read.load(profile)
  }, [profile, read])
  const check = () => {
    setApproved('')
    setFailure('')
    setCompleted(new Map())
    void read.load(profile)
  }
  const busy = pending || state.status !== 'ready'
  const rows = state.value?.skills ?? []
  const ready = rows.filter(
    row => row.status === 'update_available' && !row.modified && !blocked(row) && !completed.has(row.name),
  )
  const apply = async (chosen: readonly SkillUpdate[]) => {
    if (busy) return
    setPending(true)
    setFailure('')
    try {
      const client = await backends.client(profile)
      for (const row of chosen) {
        // oxlint-disable-next-line no-await-in-loop -- each update commits to the same profile lock
        const done = await client.call('skills.update', {
          name: row.name,
          revision: row.revision,
          overwrite: row.modified && approved === row.revision,
        })
        setCompleted(previous => new Map(previous).set(row.name, done.backup))
      }
    } catch (error) {
      setFailure(error instanceof Error ? error.message : t.t('skills.hub.actionFailed'))
    } finally {
      setApproved('')
      await refresh()
      setPending(false)
    }
  }
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
    >
      <DialogContent closeLabel={pending ? null : t.t('common.close')} className="max-w-[min(92vw,42rem)]">
        <DialogTitle>{t.t('skills.hub.updateAll')}</DialogTitle>
        <DialogDescription>{profile} · Updates keep a backup of the previous version.</DialogDescription>
        {state.status === 'loading' && <p role="status">{t.t('common.loading')}</p>}
        {(failure || state.status === 'failed') && (
          <p role="alert" className="cap-error">
            {failure ||
              (state.status === 'failed' && state.error instanceof Error
                ? state.error.message
                : t.t('skills.plugins.checkFailed'))}
          </p>
        )}
        <div className="flex justify-end gap-2">
          <Button variant="outline" disabled={pending || state.status === 'loading'} onClick={check}>
            {t.t('common.refresh')}
          </Button>
          <Button disabled={busy || ready.length === 0} loading={pending} onClick={() => void apply(ready)}>
            {t.t('skills.hub.updateAll')} ({ready.length})
          </Button>
        </div>
        {state.status === 'ready' && !rows.length && <p>No Hub skills are installed.</p>}
        {rows.map(row => (
          <section key={row.name} data-hub-update={row.name} className="grid gap-2 text-xs wrap-anywhere">
            <div>
              <strong>{row.name}</strong> · {row.identifier}
            </div>
            {completed.has(row.name) ? (
              <p role="status" className="select-text">
                Updated. Backup at {completed.get(row.name)}
              </p>
            ) : row.status === 'update_available' ? (
              <>
                <details open={row.findings.length > 0}>
                  <summary>
                    {t.t('skills.hub.scan')} · {row.trust} · {row.verdict}
                  </summary>
                  {row.findings.map((finding, i) => (
                    <p key={i}>{finding}</p>
                  ))}
                </details>
                {blocked(row) ? (
                  <p role="alert" className="cap-error">
                    {t.t('skills.hub.policyBlock')}
                  </p>
                ) : (
                  <div className="flex items-center gap-3">
                    {row.modified && (
                      <label className="flex items-center gap-2">
                        <input
                          type="checkbox"
                          checked={approved === row.revision}
                          disabled={busy}
                          onChange={event => setApproved(event.currentTarget.checked ? row.revision : '')}
                        />
                        Replace my local edits to {row.name}
                      </label>
                    )}
                    <Button
                      variant="outline"
                      className="ms-auto"
                      disabled={busy || (row.modified && approved !== row.revision)}
                      onClick={() => void apply([row])}
                    >
                      {t.t('common.update')}
                    </Button>
                  </div>
                )}
              </>
            ) : row.status === 'up_to_date' ? (
              <p>{row.modified ? 'Up to date with local edits' : 'Up to date'}</p>
            ) : (
              <p role="alert" className="cap-error">
                {row.error || 'The installed files are missing.'}
              </p>
            )}
          </section>
        ))}
      </DialogContent>
    </Dialog>
  )
}
