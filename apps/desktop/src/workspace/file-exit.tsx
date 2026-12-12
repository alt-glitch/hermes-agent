/** A quit affects every window. Report just a dirty bit to main. Only the
 * owning window lists its files, saves them or discards a reviewed draft. */
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { pendingEdits } from './edits'
import { writeEdit } from './file-write'

export const FileExitGuard = () => {
  const {
    bridge,
    workspace: { edits },
  } = useServices()
  const [open, setOpen] = useState(false)
  useEffect(() => {
    let dirty = false
    const report = () => {
      const next = pendingEdits(edits.drafts.get()).length > 0
      if (next === dirty) return
      dirty = next
      bridge.send('app.activeWork', { unsavedFiles: dirty })
      if (!dirty) setOpen(false)
    }
    const stop = edits.drafts.subscribe(report)
    report()
    const ask = bridge.on('app.command', command => {
      if (command === 'review-unsaved' && dirty) setOpen(true)
    })
    const check = (event: BeforeUnloadEvent) => {
      if (!dirty) return
      event.preventDefault()
      setOpen(true)
    }
    window.addEventListener('beforeunload', check)
    return () => {
      stop()
      ask()
      window.removeEventListener('beforeunload', check)
    }
  }, [bridge, edits])
  return open ? <FileExitDialog close={() => setOpen(false)} /> : null
}

const FileExitDialog = ({ close }: { readonly close: () => void }) => {
  const {
    bridge,
    workspace: { edits },
  } = useServices()
  const drafts = useStore(edits.drafts)
  const files = pendingEdits(drafts)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  const busy = saving || files.some(file => file.edit.state === 'saving')
  const save = async () => {
    setSaving(true)
    setError('')
    try {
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
    if (!busy && edits.drafts.get() === drafts) for (const { key } of files) edits.write(key, null)
  }
  return (
    <DialogFrame
      open
      onOpenChange={next => {
        if (!next && !busy) close()
      }}
      title="Unsaved file edits"
      description="Resolve these edits in this window, then try again."
    >
      <ul className="max-h-[32vh] space-y-2 overflow-auto text-sm break-all">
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
        <button className="app-dialog-button" type="button" onClick={close}>
          Keep editing
        </button>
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
