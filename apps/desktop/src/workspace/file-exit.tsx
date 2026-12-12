/** A quit affects every window. Report just a dirty bit to main. Only the
 * owning window lists its files, saves them or discards a reviewed draft. */
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { outgoing } from '../composer/draft'
import type { ReadStore } from '../core/store'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { pendingEdits } from './edits'
import { writeEdit } from './file-write'

export const FileExitGuard = ({ switching }: { readonly switching: ReadStore<boolean> }) => {
  const {
    bridge,
    workspace: { edits, tabs },
  } = useServices()
  const open = useStore(tabs.reviewUnsaved)
  const leaving = useStore(switching)
  useEffect(() => {
    let dirty = false
    const report = () => {
      const next = tabs.unsaved.get().length > 0 || pendingEdits(edits.drafts.get()).length > 0
      if (next === dirty) return
      dirty = next
      bridge.send('app.activeWork', { unsavedFiles: dirty })
      if (!dirty) {
        tabs.reviewUnsaved.set(false)
        // Credential revocation may have closed the old connection while
        // its draft was still in memory. Finish switching once it's safe.
        if (switching.get()) window.location.reload()
      }
    }
    const stop = edits.drafts.subscribe(report)
    const stopChats = tabs.unsaved.subscribe(report)
    report()
    const ask = bridge.on('app.command', command => {
      if (command === 'review-unsaved' && dirty) tabs.reviewUnsaved.set(true)
    })
    const check = (event: BeforeUnloadEvent) => {
      if (!dirty) return
      event.preventDefault()
      tabs.reviewUnsaved.set(true)
    }
    window.addEventListener('beforeunload', check)
    return () => {
      stop()
      stopChats()
      ask()
      window.removeEventListener('beforeunload', check)
    }
  }, [bridge, edits, tabs, switching])
  return open ? <FileExitDialog leaving={leaving} close={() => tabs.reviewUnsaved.set(false)} /> : null
}

const FileExitDialog = ({ close, leaving }: { readonly close: () => void; readonly leaving: boolean }) => {
  const {
    bridge,
    workspace: { edits, tabs },
  } = useServices()
  const chats = useStore(tabs.unsaved)
  const drafts = useStore(edits.drafts)
  const files = pendingEdits(drafts)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const busy = saving || files.some(file => file.edit.state === 'saving')
  const save = async () => {
    setSaving(true)
    setError('')
    try {
      for (const { buffer } of chats) buffer.ensureSaved()
      for (const { key, profile, path, edit } of files) {
        if (edits.drafts.get().get(key) !== edit) break
        // oxlint-disable-next-line no-await-in-loop -- stop at the first conflict or failure
        await edits.save(key, current => writeEdit(bridge, profile, path, current))
        if (edits.drafts.get().has(key)) {
          setError('The file changed. Review it in the editor before saving.')
          break
        }
      }
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setSaving(false)
    }
  }
  const discard = () => {
    if (busy || edits.drafts.get() !== drafts || tabs.unsaved.get() !== chats) return
    try {
      for (const { buffer, shown } of chats) buffer.discardUnsaved(shown)
      for (const { key } of files) edits.write(key, null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    }
  }
  return (
    <DialogFrame
      open
      onOpenChange={next => {
        if (!next && !busy && !leaving) close()
      }}
      title={chats.length ? 'Unsaved changes' : 'Unsaved file edits'}
      description={
        leaving
          ? 'The gateway changed. Save or discard these edits to continue.'
          : 'Resolve these edits in this window, then try again.'
      }
    >
      <ul className="max-h-[32vh] space-y-2 overflow-auto text-sm break-all">
        {chats.map(({ profile, shown, id }) => (
          <li key={id} className="select-text">
            <strong>{profile}</strong> · Chat draft
            {shown.files.map(file => ' · ' + file.name).join('')}
            <p className="whitespace-pre-wrap">{outgoing(shown.draft).text}</p>
          </li>
        ))}
        {files.map(({ key, path, profile, edit }) => (
          <li key={key}>
            <strong>{profile}</strong> · {path}
            {edit.state === 'saving' ? ' · Saving…' : ''}
          </li>
        ))}
      </ul>
      {error && (
        <p className="app-dialog-error" role="alert">
          {error}
        </p>
      )}
      <div className="app-dialog-footer flex-wrap">
        {!leaving && (
          <button className="app-dialog-button" type="button" onClick={close}>
            Keep editing
          </button>
        )}
        <button className="app-dialog-button" type="button" disabled={busy} onClick={discard}>
          Discard changes
        </button>
        <button
          className="app-dialog-button"
          type="button"
          data-variant="primary"
          disabled={busy}
          onClick={() => void save()}
        >
          Save all
        </button>
      </div>
    </DialogFrame>
  )
}
