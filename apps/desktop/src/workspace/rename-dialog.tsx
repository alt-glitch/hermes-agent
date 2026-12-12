import { useState } from 'react'
import { useServices } from '../app/services'
import { DialogFrame } from '../menus/dialogs'

export const RenameDialog = ({
  initial,
  close,
  rename,
}: {
  readonly initial: string
  readonly close: () => void
  readonly rename: (name: string) => Promise<void>
}) => {
  const { t } = useServices()
  const [name, setName] = useState(initial)
  const [failure, setFailure] = useState('')
  const [pending, setPending] = useState(false)
  const submit = async () => {
    if (pending || !name.trim()) return
    setPending(true)
    try {
      await rename(name)
      close()
    } catch (error) {
      setFailure(error instanceof Error ? error.message : String(error))
      setPending(false)
    }
  }
  return (
    <DialogFrame
      open
      title={t.t('fileMenu.renameTitle')}
      onOpenChange={open => {
        if (!open && !pending) close()
      }}
    >
      <form
        onSubmit={event => {
          event.preventDefault()
          void submit()
        }}
      >
        <input
          aria-label={t.t('fileMenu.renameLabel')}
          value={name}
          onChange={event => setName(event.currentTarget.value)}
          disabled={pending}
          className="app-dialog-input"
        />
        {failure && <p role="alert">{failure}</p>}
        <div className="app-dialog-footer">
          <button className="app-dialog-button" type="button" disabled={pending} onClick={close}>
            {t.t('common.cancel')}
          </button>
          <button
            className="app-dialog-button"
            data-variant="primary"
            type="submit"
            disabled={pending || !name.trim()}
          >
            {t.t('common.save')}
          </button>
        </div>
      </form>
    </DialogFrame>
  )
}
