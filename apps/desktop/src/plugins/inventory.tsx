/**
 * A desktop plugin's detail (main's catalogue detail for a package's desktop half): its state, what it adds
 * (pages and commands run from here), its folder, and the review that enables it. Machine-local plugins stay
 * independent of the Market's selected agent. The review is part of the same dialog: enabling always shows the
 * exact code and its digest first, and an edit to the file needs another review.
 */
import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import type { DesktopPlugin } from './runtime'

/** A state that has code loaded or waiting to load, so Disable applies. */
const running = (state: DesktopPlugin['state']) => state !== 'disabled'

export const DesktopPluginDialog = ({
  id,
  reviewing = false,
  close,
}: {
  readonly id: string
  /** Open on the code review (the card's switch turned on). */
  readonly reviewing?: boolean
  readonly close: () => void
}) => {
  const { desktopPlugins, bridge, navigate, t } = useServices()
  const { plugins, pending } = useStore(desktopPlugins.state)
  const [review, setReview] = useState(reviewing)
  const [error, fail] = useState('')
  const [working, busy] = useState(false)
  const row = plugins.find(plugin => plugin.id === id)
  // The folder went away (removed, uninstalled, renamed): nothing is left to show.
  if (!row) return null
  const change = async (operation: () => Promise<void>, after: () => void = () => setReview(false)) => {
    fail('')
    busy(true)
    try {
      await operation()
      after()
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : String(reason))
    } finally {
      busy(false)
    }
  }
  const uninstall = async ({ id: plugin, digest }: DesktopPlugin) => {
    if (await bridge.invoke('desktopPlugins.remove', { id: plugin, digest })) await desktopPlugins.refresh()
  }
  const disabled = pending || working
  return (
    <Dialog
      open
      onOpenChange={open => {
        if (!open && !working) close()
      }}
    >
      <DialogContent closeLabel={working ? null : t.t('common.close')}>
        {review && row.digest ? (
          <>
            <DialogTitle>Review {row.id}</DialogTitle>
            <DialogDescription>
              This local plugin runs on this computer across profiles. It can add pages, commands and status
              items, and store its own settings. Only enable code you trust. Changes require another review.
            </DialogDescription>
            <p className="text-xs select-text wrap-anywhere">
              {row.path}
              <br />
              SHA-256 · {row.digest}
            </p>
            <pre
              dir="ltr"
              className="max-h-[38vh] overflow-auto rounded bg-(--ui-bg-quaternary) p-2 text-xs select-text"
            >
              {row.source}
            </pre>
            {error && (
              <p className="cap-error" role="alert">
                {error}
              </p>
            )}
            <div className="flex justify-end gap-2">
              <Button
                disabled={working}
                onClick={() => {
                  fail('')
                  setReview(false)
                }}
                variant="outline"
              >
                {t.t('common.cancel')}
              </Button>
              <Button disabled={disabled} onClick={() => void change(() => desktopPlugins.enable(row))}>
                Enable this version
              </Button>
            </div>
          </>
        ) : (
          <>
            <DialogTitle>{row.name}</DialogTitle>
            <DialogDescription>
              Desktop plugin · {row.state} · {t.t('skillDeepLink.thisComputer')}
            </DialogDescription>
            <p className="text-xs select-text wrap-anywhere">{row.path}</p>
            {row.state === 'changed' && (
              <p role="alert">The file changed. Review the new version to enable it.</p>
            )}
            {(row.problem || error) && (
              <p role="alert" className="cap-error">
                {row.problem || error}
              </p>
            )}
            <div className="flex flex-wrap gap-2">
              {row.slots
                .filter(slot => slot.kind !== 'status')
                .map(slot => (
                  <Button
                    key={slot.kind + '/' + slot.id}
                    size="xs"
                    variant="outline"
                    onClick={() => {
                      if (slot.kind === 'command') {
                        desktopPlugins.run(row.id, slot.id)
                        return
                      }
                      close()
                      navigate({ kind: 'extension', path: '/plugins/' + row.id + '/' + slot.id })
                    }}
                  >
                    {slot.title}
                  </Button>
                ))}
            </div>
            <div className="flex flex-wrap justify-end gap-2">
              <Button
                size="xs"
                variant="ghost"
                onClick={() => bridge.send('shell.reveal', { path: row.path })}
              >
                Show in folder
              </Button>
              <Button
                size="xs"
                variant="ghost"
                disabled={disabled}
                onClick={() =>
                  void change(
                    () => desktopPlugins.reload(),
                    () => undefined,
                  )
                }
              >
                Reload desktop plugins
              </Button>
              {row.digest && (
                <Button
                  size="xs"
                  variant="outline"
                  disabled={disabled}
                  onClick={() => void change(() => uninstall(row), close)}
                >
                  Uninstall desktop plugin
                </Button>
              )}
              {running(row.state) && (
                <Button
                  size="xs"
                  variant="outline"
                  disabled={disabled}
                  onClick={() =>
                    void change(
                      () => desktopPlugins.disable(row.id),
                      () => undefined,
                    )
                  }
                >
                  Disable
                </Button>
              )}
              {row.digest && (
                <Button
                  size="xs"
                  disabled={disabled}
                  onClick={() => {
                    fail('')
                    setReview(true)
                  }}
                >
                  Review code
                </Button>
              )}
            </div>
          </>
        )}
      </DialogContent>
    </Dialog>
  )
}
