/** The gateway creates the archive. Main streams it to an authenticated cloud machine. */
import { parseProfileId } from '@hermes/desktop-ipc'
import type { CloudDiscovery, CloudMachine, CloudTransferStatus } from '@hermes/desktop-ipc'
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { CLOUD_AGENT_PARAM } from '../move-to-cloud/move-to-cloud-page'
import { checked, useGateways } from '../gateways/use-gateways'
import { ConfirmDialog } from '../menus/dialogs'
import { Button, Card, LinkRow, Section } from './blocks'
import { settingsRoute } from './tabs'

type Directory = Extract<CloudDiscovery, { ok: true }>

export const CloudTransfer = () => {
  const { bridge, backends, t, navigate } = useServices()
  const { view, failed } = useGateways(bridge)
  const [busy, setBusy] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [refresh, setRefresh] = useState(0)
  const [directory, setDirectory] = useState<Directory | null>(null)
  const signedIn = view?.cloud.signedIn ?? false
  const local = backends.connection === 'local'
  useEffect(() => {
    let active = true
    setDirectory(null)
    if (!local || !signedIn) return
    void bridge.invoke('cloud.discover').then(
      response => {
        if (!active) return
        if (response.ok) {
          setProblem(null)
          return setDirectory(response)
        }
        return setProblem(response.message)
      },
      error => active && setProblem(String(error)),
    )
    return () => {
      active = false
    }
  }, [signedIn, local, bridge, refresh])
  if (!local || failed)
    return <Button onClick={() => navigate(settingsRoute('gateway'))}>{t.t('settings.nav.gateway')}</Button>
  if (!view) return <p>{t.t('common.loading')}</p>
  const signIn = async () => {
    setBusy(true)
    setProblem(null)
    try {
      const result = await bridge.invoke('cloud.signIn')
      if (!result.ok && !result.cancelled) setProblem(result.message)
    } catch (error) {
      setProblem(String(error))
    } finally {
      setBusy(false)
    }
  }
  return (
    <div className="s-backup-signin">
      {problem && <div role="alert">{problem}</div>}
      {!signedIn ? (
        <>
          <p className="s-backup-signin-title">{t.t('settings.backup.signInTitle')}</p>
          <p className="s-backup-help">{t.t('settings.backup.signInHelp')}</p>
          <Button tone="primary" disabled={busy} onClick={() => void signIn()}>
            {t.t('settings.backup.signIn')}
          </Button>
        </>
      ) : directory ? (
        <TransferChoices
          key={directory.accountId}
          directory={directory}
          portal={view.cloud.portal}
          onRefresh={() => setRefresh(n => n + 1)}
        />
      ) : problem ? (
        <Button onClick={() => setRefresh(n => n + 1)}>{t.t('common.retry')}</Button>
      ) : (
        <p>{t.t('common.loading')}</p>
      )}
    </div>
  )
}

const TransferChoices = ({
  directory,
  portal,
  onRefresh,
}: {
  readonly directory: Directory
  readonly portal: string
  readonly onRefresh: () => void
}) => {
  const { bridge, backends, t, route } = useServices()
  // The agent a move-to-cloud link named: marked in the list, never picked for the user.
  const hint = useStore(route, now =>
    now.kind === 'page' ? (now.query[CLOUD_AGENT_PARAM] ?? '').trim() : '',
  )
  const [chosen, setChosen] = useState<CloudMachine | null>(null)
  const [accepted, setAccepted] = useState(false)
  const [preparing, setPreparing] = useState(false)
  const [undo, setUndo] = useState(false)
  const [problem, setProblem] = useState<string | null>(null)
  const [status, setStatus] = useState<CloudTransferStatus | null>(null)
  const [listing, setListing] = useState(false)
  const generation = useRef(0)
  const { accountId, machines } = directory
  const running =
    status?.phase === 'uploading' || status?.phase === 'restoring' || status?.phase === 'undoing'
  const target = machines.find(machine => machine.id === status?.machineId)
  useEffect(() => {
    const token = ++generation.current
    const query = async () => {
      const result = await bridge.invoke('cloud.transfer', { kind: 'status', accountId })
      if (token === generation.current) setStatus(result)
    }
    if (!status || running) {
      const timer = setTimeout(() => void query().catch(error => setProblem(String(error))), status ? 600 : 0)
      return () => {
        clearTimeout(timer)
        generation.current++
      }
    }
    return () => {
      generation.current++
    }
  }, [accountId, bridge, status, running])
  const start = async (machine: CloudMachine) => {
    if (preparing || !accepted) return
    setPreparing(true)
    setProblem(null)
    setListing(false)
    const token = generation.current
    try {
      const profile = parseProfileId(backends.home())
      if (!profile) throw new Error(t.t('settings.backup.backupFailed'))
      const client = await backends.client(profile)
      const result = await client.call('maintenance.run', { action: 'backup', routines_paused: true })
      if (generation.current !== token) return
      const archive = result.path?.split(/[\\/]/).at(-1)
      if (!result.success || !archive) throw new Error(result.output || t.t('settings.backup.backupFailed'))
      setStatus(
        await bridge.invoke('cloud.transfer', {
          kind: 'start',
          accountId,
          machineId: machine.id,
          confirmed: true,
          profile,
          archive,
        }),
      )
      setChosen(null)
      setAccepted(false)
    } catch (error) {
      setProblem(String(error))
    } finally {
      setPreparing(false)
    }
  }
  const openAgent = async (machineId: string) => {
    const result = checked(await bridge.invoke('cloud.reconnect', { accountId, machineId }))
    checked(await bridge.invoke('connections.setPrimary', { id: result.id, now: true }))
  }
  const reset = () => {
    setListing(true)
    setChosen(null)
    setAccepted(false)
    setProblem(null)
  }
  const error = problem && (
    <p role="alert">
      {problem} <Button onClick={onRefresh}>{t.t('common.retry')}</Button>
    </p>
  )
  if (!status) return error || <p>{t.t('common.loading')}</p>
  const info = { agent: target?.name ?? status.machineId }
  if (preparing) return <p role="status">{t.t('settings.backup.stepBackup')}</p>
  if (running)
    return (
      <>
        {error}
        <p role="status">
          {status.phase === 'uploading'
            ? t.t('settings.backup.stepUpload')
            : status.phase === 'undoing'
              ? t.t('settings.backup.undoing')
              : t.t('settings.backup.stepRestore', info)}
        </p>
        {status.phase === 'uploading' && (
          <>
            <progress max={1} value={status.fraction} />
            <Button
              onClick={() => {
                void bridge
                  .invoke('cloud.transfer', { kind: 'cancel', accountId, machineId: status.machineId })
                  .catch(e => setProblem(String(e)))
              }}
            >
              {t.t('settings.backup.cancel')}
            </Button>
          </>
        )}
      </>
    )
  if (!listing && status.phase !== 'idle')
    return (
      <>
        {error}
        <p className="s-backup-signin-title" role="status">
          {t.t(
            status.phase === 'failed'
              ? 'settings.backup.errorTitle'
              : status.phase === 'undone'
                ? 'settings.backup.undoneTitle'
                : 'settings.backup.doneTitle',
          )}
        </p>
        {status.message && <p role="alert">{status.message}</p>}
        {status.phase === 'failed' && status.undoable && <p>{t.t('settings.backup.partialHelp', info)}</p>}
        {status.phase === 'complete' && <p>{t.t('settings.backup.doneHelp', info)}</p>}
        {status.phase === 'undone' && <p>{t.t('settings.backup.undoneHelp', info)}</p>}
        {status.messagingOff.length > 0 && (
          <p>{t.t('settings.backup.botsOff', { ...info, bots: status.messagingOff.join(', ') })}</p>
        )}
        {status.routinesPaused > 0 && (
          <p>{t.t('settings.backup.routinesPaused', { ...info, count: status.routinesPaused })}</p>
        )}
        {status.gatewayDown && <p role="alert">{t.t('settings.backup.gatewayDown', info)}</p>}
        {status.phase === 'complete' && (
          <Button
            tone="primary"
            onClick={() => void openAgent(status.machineId).catch(e => setProblem(String(e)))}
          >
            {t.t('settings.backup.openAgent')}
          </Button>
        )}
        {status.undoable && <Button onClick={() => setUndo(true)}>{t.t('settings.backup.undo')}</Button>}
        <Button onClick={reset}>{t.t('settings.backup.startAgain')}</Button>
        {undo && (
          <ConfirmDialog
            open
            onOpenChange={setUndo}
            title={t.t('settings.backup.undo')}
            description={t.t('settings.backup.undoneHelp', info)}
            confirmLabel={t.t('settings.backup.undo')}
            busyLabel={t.t('settings.backup.undoing')}
            failedLabel={t.t('settings.backup.errorTitle')}
            onConfirm={async () =>
              setStatus(
                await bridge.invoke('cloud.transfer', {
                  kind: 'undo',
                  accountId,
                  machineId: status.machineId,
                  confirmed: true,
                }),
              )
            }
          />
        )}
      </>
    )
  if (!chosen)
    return (
      <>
        {error}
        <Section
          title={t.t('settings.backup.chooseAgent')}
          description={directory.team}
          aside={
            <Button size="sm" onClick={onRefresh}>
              {t.t('features.cloudMachines.refresh')}
            </Button>
          }
        >
          {!machines.length && (
            <>
              <p>{t.t('settings.backup.noAgentsTitle')}</p>
              <p>{t.t('settings.backup.noAgentsHelp')}</p>
            </>
          )}
          <Card>
            {machines.map(machine =>
              machine.url && machine.status !== 'STOPPED' ? (
                <LinkRow
                  key={machine.id}
                  label={machine.name}
                  description={machine.url}
                  value={machine.status}
                  pressed={hint !== '' && machine.name === hint}
                  onClick={() => setChosen(machine)}
                />
              ) : (
                <p className="s-note" key={machine.id}>
                  {machine.name} · {t.t('settings.backup.down')}
                </p>
              ),
            )}
          </Card>
          <Button
            onClick={() =>
              void bridge.invoke('shell.openExternal', { url: portal }).catch(e => setProblem(String(e)))
            }
          >
            {t.t('settings.backup.openPortal')}
          </Button>
        </Section>
      </>
    )
  const label = { agent: chosen.name }
  return (
    <>
      {error}
      <p className="s-backup-signin-title">{t.t('settings.backup.confirmTitle', label)}</p>
      <p>
        {directory.team} · {chosen.url}
      </p>
      <strong>{t.t('settings.backup.replacesTitle')}</strong>
      <p>{t.list('settings.backup.replaces').join(', ')}</p>
      <strong>{t.t('settings.backup.keepsTitle')}</strong>
      <p>{t.list('settings.backup.keeps').join(', ')}</p>
      <p>{t.t('settings.backup.backupHelp')}</p>
      <p>{t.t('settings.backup.botNote', label)}</p>
      <p>{t.t('settings.backup.undoNote', label)}</p>
      <label>
        <input type="checkbox" checked={accepted} onChange={e => setAccepted(e.target.checked)} />{' '}
        {t.t('settings.backup.acknowledge', label)}
      </label>
      <div className="s-backup-row">
        <Button onClick={reset}>{t.t('settings.backup.cancel')}</Button>
        <Button disabled={!accepted} tone="primary" onClick={() => void start(chosen)}>
          {t.t('settings.backup.replace', label)}
        </Button>
      </div>
    </>
  )
}
