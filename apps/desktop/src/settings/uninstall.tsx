/**
 * Settings > About > Uninstall (main's uninstall-section.tsx): the three ways out the command line
 * has (the app only; the app and the agent, data kept; everything), a confirm step that says what
 * goes, then main quits the app and finishes the job (`uninstall.run`). An install the OS or a
 * package manager owns shows how to remove it there instead, never a way to remove it from here.
 * Nothing is shown while main has not answered or could not say what is installed.
 */

import type { UninstallMode, UninstallSummary } from '@hermes/desktop-ipc'
import { IconTrash } from '@tabler/icons-react'
import { useEffect, useState } from 'react'
import { useServices } from '../app/services'
import { Button, Card, LinkRow, Note, Section } from './blocks'
import './uninstall.css'

/** `lite` and `full` remove the agent: offered only when it is installed here. */
const OPTIONS: readonly { readonly mode: UninstallMode; readonly removesAgent: boolean }[] = [
  { mode: 'gui', removesAgent: false },
  { mode: 'lite', removesAgent: true },
  { mode: 'full', removesAgent: true },
]

export const UninstallSection = () => {
  const { t, bridge } = useServices()
  const [summary, setSummary] = useState<UninstallSummary | null>(null)
  const [pending, setPending] = useState<UninstallMode | null>(null)
  const [running, setRunning] = useState(false)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let live = true
    // A summary that fails must not offer a destructive fallback: the section stays hidden.
    bridge.invoke('uninstall.summary').then(
      result => live && setSummary(result),
      () => undefined,
    )
    return () => {
      live = false
    }
  }, [bridge])

  if (summary === null) return null
  const k = 'settings.uninstallSection'

  if (!summary.codeRemovalAllowed) {
    if (summary.nativeRemovalInstructions === null) return null
    return (
      <Section title={t.t(`${k}.uninstallHermes`)}>
        <Card>
          <div className="s-uninstall">
            <Note>{t.t(`${k}.managedBody`)}</Note>
            <p className="s-uninstall-steps">{summary.nativeRemovalInstructions}</p>
            <Note>{t.t(`${k}.dataKept`, { path: summary.hermesHome })}</Note>
            {summary.platform === 'win32' && (
              <Button onClick={() => void bridge.invoke('uninstall.openAppsSettings')} size="sm">
                {t.t(`${k}.openAppsSettings`)}
              </Button>
            )}
          </div>
        </Card>
      </Section>
    )
  }

  const confirm = async (mode: UninstallMode) => {
    setRunning(true)
    setError(null)
    try {
      const result = await bridge.invoke('uninstall.run', { mode })
      // On success the app quits in a moment: the spinner stays until it does.
      if (result.ok) return
      setError(result.message)
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure))
    }
    setRunning(false)
    setPending(null)
  }

  return (
    <Section title={t.t(`${k}.dangerZone`)}>
      <Card>
        {pending === null ? (
          <div className="s-uninstall">
            <Note>{t.t(`${k}.chooseHowMuch`)}</Note>
            {OPTIONS.filter(option => summary.agentInstalled || !option.removesAgent).map(option => (
              <LinkRow
                description={t.t(`${k}.options.${option.mode}.description`)}
                icon={<IconTrash aria-hidden size={16} />}
                key={option.mode}
                label={t.t(`${k}.options.${option.mode}.title`)}
                onClick={() => {
                  setError(null)
                  setPending(option.mode)
                }}
              />
            ))}
            {error !== null && <p className="s-uninstall-error">{error}</p>}
          </div>
        ) : (
          <div className="s-uninstall" data-confirm>
            <p className="s-uninstall-error">{t.t(`${k}.confirmUninstall`)}</p>
            <Note>{t.t(`${k}.confirmBody`, { what: t.t(`${k}.options.${pending}.consequence`) })}</Note>
            {summary.runningAppPath !== null && (
              <Note>
                {t.t(`${k}.appLabel`)} <code>{summary.runningAppPath}</code>
              </Note>
            )}
            <div className="s-uninstall-actions">
              <Button disabled={running} onClick={() => void confirm(pending)} tone="primary">
                {running ? t.t(`${k}.uninstalling`) : t.t(`${k}.yesUninstall`)}
              </Button>
              <Button disabled={running} onClick={() => setPending(null)} tone="ghost">
                {t.t('common.cancel')}
              </Button>
            </div>
          </div>
        )}
      </Card>
    </Section>
  )
}
