import type { GroupRecord } from '@hermes/desktop-ipc'
import {
  newRequestId,
  type Group,
  type GroupAttachment,
  type GroupLog,
  type RoomId,
  type WireClient,
} from '@hermes/wire'
import { useEffect, useMemo, useRef, useState } from 'react'
import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { Button } from '../ui/button'
import { admitted, matchesRoom, roomJournal, submitGroup } from './group-send'

const describe = (reason: unknown) => (reason instanceof Error ? reason.message : String(reason))

export function useGroupRecovery(room: RoomId, log: GroupLog | null, busy: boolean) {
  const { bridge, backends, t, route } = useServices()
  const journal = useMemo(() => roomJournal(bridge, backends, room), [bridge, backends, room])
  const [entry, save] = useState<GroupRecord | null>()
  const [draft, change] = useState('')
  /** Files uploaded for the next message, in the order the user added them. */
  const [files, setFiles] = useState<readonly GroupAttachment[]>([])
  const [uploading, setUploading] = useState(0)
  const [error, setError] = useState('')
  const [reload, setReload] = useState(0)
  const [confirm, setConfirm] = useState<string | null>(null)
  const [delivered, setDelivered] = useState<string | null>(null)
  const [editing, setEditing] = useState<string | null>(null)
  const alive = useRef(false)
  const sending = useRef(false)

  useEffect(() => {
    let stopped = false
    alive.current = true
    const restore = async () => {
      const { current } = await journal()
      if (stopped) return
      save(current)
      if (current && 'post' in current && !current.post.attempts) {
        setEditing(current.version)
        change(words => words || current.post.text)
        setError(t.t('plugins.hermesBots.canonical.sendRefused'))
      } else setError('')
    }
    void restore().catch(reason => {
      if (!stopped) setError(describe(reason))
    })
    return () => {
      stopped = true
      alive.current = false
    }
  }, [journal, reload, t])

  const events = log?.events
  const epoch = log?.group.epoch
  const post = entry && 'post' in entry ? entry.post : null
  const previous = entry && 'previous' in entry ? entry.previous : null
  const pending = !!entry && entry.version !== editing
  const acknowledged = !!entry && entry.version === delivered
  const canRetry = !!(log && post?.attempts && !acknowledged && matchesRoom(log.group, post))
  useEffect(() => {
    if (!entry || !post?.attempts || !events || epoch === undefined || busy) return
    let stopped = false
    const settle = async () => {
      if (!(await admitted({ events, epoch }, post)) || stopped || sending.current) return
      setDelivered(entry.version)
      const result = await journal({ expected: entry.version, next: null })
      if (!stopped) {
        save(result.current)
        setError('')
      }
    }
    void settle().catch(reason => {
      if (!stopped) setError(describe(reason))
    })
    return () => {
      stopped = true
    }
  }, [entry, post, events, epoch, busy, journal])

  async function send(client: WireClient, group: Group, retry: boolean, valid: () => boolean) {
    if (sending.current || entry === undefined || pending !== retry) return
    sending.current = true
    setError('')
    const page = route.get()
    let version: string | null = null
    try {
      const outcome = await submitGroup({
        group,
        client,
        journal,
        current: entry,
        text: draft,
        files,
        retry,
        active: () =>
          alive.current && route.get() === page && client.hello?.profile === backends.home() && valid(),
        saved: current => {
          save(current)
          version = current?.version ?? null
        },
      })
      if (outcome === 'changed') setError(t.t('plugins.hermesBots.canonical.sendSettledElsewhere'))
      if (outcome === 'acknowledged') setDelivered(version)
      if (outcome === 'refused') {
        setEditing(version)
        setError(t.t('plugins.hermesBots.canonical.sendRefused'))
      }
      if (!retry && (outcome === 'sent' || outcome === 'uncertain' || outcome === 'acknowledged')) {
        change(words => (words === draft ? '' : words))
        setFiles(current => current.filter(file => !files.includes(file)))
      }
    } finally {
      sending.current = false
    }
  }

  /** Keep one file for the next message (main: up to 8, each at most 15 MB). */
  async function attach(client: WireClient, file: File) {
    setError('')
    if (file.size > 15_000_000) {
      setError(t.t('plugins.hermesBots.group.attachmentTooLarge', { name: file.name }))
      return
    }
    setUploading(n => n + 1)
    try {
      const bytes = new Uint8Array(await file.arrayBuffer())
      const added = await client.call('groups.upload', {
        room_id: room,
        upload_id: newRequestId(),
        name: file.name || 'file',
        mime: file.type || 'application/octet-stream',
        data: bytes.toBase64(),
      })
      setFiles(current => (current.length < 8 ? [...current, added] : current))
    } catch (reason) {
      setError(describe(reason))
    } finally {
      setUploading(n => n - 1)
    }
  }
  const detach = (file: GroupAttachment) => setFiles(current => current.filter(item => item !== file))

  const ready = entry !== undefined
  const recovery = (retryPost: () => void) => (
    <>
      {error && (
        <div role="alert">
          {!ready && t.t('plugins.hermesBots.canonical.journalLoadFailed')} {error}
          {!ready && (
            <button type="button" onClick={() => setReload(n => n + 1)}>
              {t.t('plugins.hermesBots.canonical.journalReload')}
            </button>
          )}
        </div>
      )}
      {entry && pending && (
        <section className="group-recovery" aria-label="Saved group message">
          <p role="status">
            {acknowledged
              ? 'Your message was posted. The saved copy still needs to be removed.'
              : post && !post.attempts
                ? 'Another window saved unsent words here. Review them before posting.'
                : previous
                  ? 'A message from an older Desktop version needs review. Check the conversation before posting again.'
                  : canRetry
                    ? t.t('plugins.hermesBots.canonical.sendMaybe')
                    : 'Group details changed. Review the saved message before starting a new post.'}
          </p>
          <p dir="auto" className="group-saved-text">
            {post?.text ?? previous?.text}
          </p>
          {!!post?.files?.length && (
            <p className="group-saved-files">{post.files.map(file => file.name).join(', ')}</p>
          )}
          {previous?.attachments && (
            <p>The previous version also saved attachments. They remain in its original record.</p>
          )}
          <div>
            {canRetry && (
              <Button
                type="button"
                variant="secondary"
                size="xs"
                className="group-retry"
                disabled={busy}
                onClick={() => retryPost()}
              >
                Retry
              </Button>
            )}
            <Button
              type="button"
              variant="ghost"
              size="xs"
              disabled={busy}
              onClick={() => setConfirm(entry.version)}
            >
              Discard saved message…
            </Button>
          </div>
          <ConfirmDialog
            open={confirm === entry.version}
            onOpenChange={open => {
              if (!open) setConfirm(null)
            }}
            title="Discard saved message?"
            description="This removes the saved copy and any attached references from this device. A message already posted stays in the group."
            confirmLabel="Discard"
            busyLabel="Discarding…"
            failedLabel="The saved message changed or could not be removed. Check the group again."
            onConfirm={async () => {
              if (confirm !== entry.version) throw new Error('The saved message changed.')
              const result = await journal({ expected: entry.version, next: null })
              save(result.current)
              if (!result.applied) throw new Error('The saved message changed.')
            }}
          />
        </section>
      )}
    </>
  )
  return { draft, change, files, uploading: uploading > 0, attach, detach, pending, ready, send, recovery }
}
