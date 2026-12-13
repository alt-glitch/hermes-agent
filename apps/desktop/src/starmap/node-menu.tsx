/**
 * A node's right-click actions: edit it (an editor over its SKILL.md or memory entry) or remove it (a
 * skill is archived, a memory deleted). The menu is anchored to a zero-size point at the click, so
 * Radix keeps it inside the window near an edge and the destructive row is never clipped off (main
 * 99979c3be2). A removal shows at once and comes back if the backend refuses it.
 */

import type { WireClient } from '@hermes/wire'
import { lazy, Suspense, useState } from 'react'

import { useServices } from '../app/services'
import { ConfirmDialog } from '../menus/dialogs'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from '../ui/dialog'
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from '../ui/dropdown-menu'

/** The editor loads with the first edit, as the other editors in the app do. */
const CodeEditor = lazy(async () => ({ default: (await import('../ui/code-editor')).CodeEditor }))

export interface MenuTarget {
  readonly id: string
  readonly kind: 'memory' | 'skill'
  readonly label: string
  /** The click, in client pixels. */
  readonly x: number
  readonly y: number
}

interface Editing {
  readonly id: string
  readonly kind: 'memory' | 'skill'
  readonly label: string
  readonly content: string
  readonly revision: string
}

const describe = (error: unknown): string => (error instanceof Error ? error.message : String(error))

export const NodeMenu = ({
  target,
  client,
  onClose,
  onRemoving,
  onChanged,
}: {
  readonly target: MenuTarget | null
  /** The backend of the profile the map belongs to. */
  readonly client: () => Promise<WireClient>
  readonly onClose: () => void
  /** Drop the node from the map now; returns the undo for a refused delete. */
  readonly onRemoving: (id: string) => () => void
  /** Read the graph again after an edit. */
  readonly onChanged: () => void
}) => {
  const { t, toasts } = useServices()
  const [editing, setEditing] = useState<Editing | null>(null)
  const [removing, setRemoving] = useState<Omit<MenuTarget, 'x' | 'y'> | null>(null)
  const [loading, setLoading] = useState(false)
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const noun = (editing?.kind ?? target?.kind) === 'memory' ? 'memory' : 'skill'

  const openEditor = async (node: MenuTarget) => {
    setLoading(true)
    setError(null)
    try {
      const detail = await (await client()).call('learning.node', { id: node.id })
      setEditing({
        id: node.id,
        kind: node.kind,
        label: node.label,
        content: detail.content,
        revision: detail.revision,
      })
      onClose()
    } catch (failure) {
      setError(describe(failure))
    } finally {
      setLoading(false)
    }
  }

  const save = async () => {
    if (editing === null || saving) return
    setSaving(true)
    setError(null)
    try {
      await (
        await client()
      ).call('learning.edit', { id: editing.id, content: editing.content, revision: editing.revision })
      setEditing(null)
      onChanged()
    } catch (failure) {
      setError(describe(failure))
    } finally {
      setSaving(false)
    }
  }

  const remove = async () => {
    if (removing === null) return
    const { id, kind, label } = removing
    const undo = onRemoving(id)
    // Not awaited: the dialog closes at once; a refusal puts the node back and says why.
    void (async () => {
      try {
        await (await client()).call('learning.delete', { id })
        if (kind === 'skill')
          toasts.show({
            kind: 'success',
            title: t.t('skills.skillArchivedTitle'),
            message: t.t('skills.skillArchivedMessage'),
          })
      } catch (failure) {
        undo()
        toasts.show({ kind: 'error', title: label, message: describe(failure) })
      }
    })()
  }

  const menuOpen = target !== null && editing === null && removing === null

  return (
    <>
      {menuOpen && (
        <DropdownMenu onOpenChange={open => !open && onClose()} open>
          <DropdownMenuTrigger asChild>
            <span
              aria-hidden
              style={{
                left: `calc(${target.x}px / var(--browser-ui-scale, 1))`,
                position: 'fixed',
                top: `calc(${target.y}px / var(--browser-ui-scale, 1))`,
              }}
            />
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start" onCloseAutoFocus={event => event.preventDefault()} side="bottom">
            <DropdownMenuLabel className="truncate text-[0.68rem] font-normal text-muted-foreground">
              {target.label}
            </DropdownMenuLabel>
            <DropdownMenuItem
              disabled={loading}
              onSelect={event => {
                // The menu stays up while the content loads; the editor closes it.
                event.preventDefault()
                void openEditor(target)
              }}
            >
              Edit {target.kind === 'memory' ? 'memory' : 'skill'}…
            </DropdownMenuItem>
            <DropdownMenuItem
              onSelect={() => setRemoving({ id: target.id, kind: target.kind, label: target.label })}
              variant="destructive"
            >
              {target.kind === 'skill' ? 'Archive skill' : 'Delete memory'}
            </DropdownMenuItem>
            {error !== null && editing === null && (
              <p className="px-2.5 pb-1 text-[0.68rem] text-destructive" role="alert">
                {error}
              </p>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
      )}

      <Dialog onOpenChange={open => !open && !saving && setEditing(null)} open={editing !== null}>
        <DialogContent className="max-w-2xl" closeLabel={t.t('common.close')}>
          <DialogHeader>
            <DialogTitle>Edit {editing?.label}</DialogTitle>
          </DialogHeader>
          <div className="h-80">
            {editing !== null && (
              <Suspense fallback={null}>
                <CodeEditor
                  filename={noun === 'skill' ? 'SKILL.md' : 'memory.md'}
                  initial={editing.content}
                  key={editing.id}
                  onChange={content =>
                    setEditing(previous => (previous ? { ...previous, content } : previous))
                  }
                  onSave={() => void save()}
                  readOnly={false}
                />
              </Suspense>
            )}
          </div>
          {error !== null && editing !== null && <p className="text-xs text-destructive">{error}</p>}
          <DialogFooter>
            <Button disabled={saving} onClick={() => setEditing(null)} type="button" variant="ghost">
              Cancel
            </Button>
            <Button disabled={saving} onClick={() => void save()} type="button">
              {saving ? 'Saving…' : 'Save'}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <ConfirmDialog
        busyLabel={removing?.kind === 'skill' ? 'Archive' : 'Delete'}
        confirmLabel={removing?.kind === 'skill' ? 'Archive' : 'Delete'}
        description={
          removing?.kind === 'skill'
            ? 'The skill is archived and can be restored with `hermes curator restore`.'
            : 'This memory is removed permanently.'
        }
        failedLabel={removing?.kind === 'skill' ? 'Archive failed' : 'Delete failed'}
        onConfirm={remove}
        onOpenChange={open => !open && setRemoving(null)}
        open={removing !== null}
        title={`${removing?.kind === 'skill' ? 'Archive' : 'Delete'} ${removing?.label ?? ''}?`}
      />
    </>
  )
}
