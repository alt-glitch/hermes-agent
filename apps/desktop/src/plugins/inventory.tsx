/** Machine-local plugins stay independent of the agent tab's selected profile. */
import { useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Button } from '../ui/button'
import { Dialog, DialogContent, DialogDescription, DialogTitle } from '../ui/dialog'
import type { DesktopPlugin } from './runtime'

export const DesktopInventory = ({ needle }: { needle: string }) => {
  const { desktopPlugins, bridge, navigate, t } = useServices()
  const { plugins, problem, pending } = useStore(desktopPlugins.state)
  const [review, setReview] = useState<DesktopPlugin | null>(null)
  const [error, fail] = useState('')
  const [working, busy] = useState(false)
  const change = async (operation: () => Promise<void>) => {
    fail('')
    busy(true)
    try {
      await operation()
      setReview(null)
    } catch (reason) {
      fail(reason instanceof Error ? reason.message : String(reason))
    } finally {
      busy(false)
    }
  }
  const root = bridge.boot.desktopPlugins
  if (!root) return null
  const uninstall = async ({ id, digest }: DesktopPlugin) => {
    if (await bridge.invoke('desktopPlugins.remove', { id, digest })) await desktopPlugins.refresh()
  }
  const matches = plugins.filter(row => (row.name + ' ' + row.id).toLowerCase().includes(needle))
  return (
    <details className="my-2 text-xs">
      <summary className="cursor-pointer py-2 font-semibold">
        Desktop plugins · {plugins.length} · {t.t('skillDeepLink.thisComputer')}
      </summary>
      <div className="grid gap-2">
        <div className="flex items-center justify-between gap-3">
          <p className="select-text wrap-anywhere">
            Add a folder containing <code>plugin.js</code> in <code>{root}</code>.
          </p>
          <Button
            variant="outline"
            disabled={pending || working}
            onClick={() => void desktopPlugins.reload()}
          >
            Reload desktop plugins
          </Button>
        </div>
        {(problem || (!review && error)) && (
          <p className="cap-error" role="alert">
            {problem || error}
          </p>
        )}
        {matches.map(row => (
          <article key={row.id} data-desktop-plugin={row.id} className="cap-card">
            <div className="flex flex-wrap items-center gap-2">
              <strong>{row.name}</strong>
              <span>{row.state}</span>
              <div className="ms-auto flex flex-wrap gap-2">
                {row.slots
                  .filter(slot => slot.kind !== 'status')
                  .map(slot => (
                    <Button
                      key={slot.kind + '/' + slot.id}
                      size="xs"
                      variant="outline"
                      onClick={() =>
                        slot.kind === 'command'
                          ? desktopPlugins.run(row.id, slot.id)
                          : navigate({ kind: 'extension', path: '/plugins/' + row.id + '/' + slot.id })
                      }
                    >
                      {slot.title}
                    </Button>
                  ))}
                {row.digest && (
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={pending || working}
                    onClick={() => {
                      fail('')
                      setReview(row)
                    }}
                  >
                    Review code
                  </Button>
                )}
                {(row.state === 'active' ||
                  row.state === 'loading' ||
                  row.state === 'failed' ||
                  row.state === 'changed') && (
                  <Button
                    size="xs"
                    disabled={pending || working}
                    onClick={() => void change(() => desktopPlugins.disable(row.id))}
                  >
                    Disable
                  </Button>
                )}
                <Button
                  size="xs"
                  variant="ghost"
                  onClick={() => bridge.send('shell.reveal', { path: row.path })}
                >
                  Show in folder
                </Button>
                {row.digest && (
                  <Button
                    size="xs"
                    variant="outline"
                    disabled={pending || working}
                    onClick={() => void change(() => uninstall(row))}
                  >
                    Uninstall desktop plugin
                  </Button>
                )}
              </div>
            </div>
            <small className="select-text wrap-anywhere">{row.path}</small>
            {row.state === 'changed' && (
              <p role="alert">The file changed. Review the new version to enable it.</p>
            )}
            {row.problem && (
              <p role="alert" className="cap-error">
                {row.problem}
              </p>
            )}
          </article>
        ))}
      </div>
      {review && (
        <Dialog
          open
          onOpenChange={open => {
            if (!open && !working) {
              fail('')
              setReview(null)
            }
          }}
        >
          <DialogContent closeLabel={working ? null : t.t('common.close')}>
            <DialogTitle>Review {review.id}</DialogTitle>
            <DialogDescription>
              This local plugin runs on this computer across profiles. It can add pages, commands and status
              items, and store its own settings. Only enable code you trust. Changes require another review.
            </DialogDescription>
            <p className="text-xs select-text wrap-anywhere">
              {review.path}
              <br />
              SHA-256 · {review.digest}
            </p>
            <pre
              dir="ltr"
              className="max-h-[38vh] overflow-auto rounded bg-(--ui-bg-quaternary) p-2 text-xs select-text"
            >
              {review.source}
            </pre>
            {error && (
              <p className="cap-error" role="alert">
                {error}
              </p>
            )}
            <Button
              disabled={working || pending}
              onClick={() => void change(() => desktopPlugins.enable(review))}
            >
              Enable this version
            </Button>
          </DialogContent>
        </Dialog>
      )}
    </details>
  )
}
