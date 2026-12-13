/**
 * Machines/Gateways: which backend this app dials (`connections.*` over IPC). "Save for next
 * restart" makes the choice primary for the next launch and keeps this one on its target
 * (`now: false`); "Save and reconnect" re-dials now.
 */

import type { ConnectionKind as Kind, SavedConnection } from '@hermes/desktop-ipc'
import { IconFileText, IconHelpCircle } from '@tabler/icons-react'
import { useRef, useState } from 'react'

import { useServices } from '../../app/services'
import { checked, reachable, useGateways, useGatewayAction, type Draft } from '../../gateways/use-gateways'
import { editorFor, GatewayEditor } from '../../gateways/editor'
import { CloudMachines } from '../../gateways/cloud'
import { Feedback, Registry } from '../../gateways/registry'
import { ManagedUpdates } from '../../gateways/managed-updates'
import '../../gateways/gateways.css'
import { Choice } from '../controls'
import { Button, Note } from '../blocks'
import { SettingRow } from '../row'

/** The Gateways tab: its Managed updates sub-page, else the connection page. */
export const GatewayPage = ({ page }: { readonly page: string | null }) =>
  page === 'managed-updates' ? <ManagedUpdates /> : <ConnectionPage />

const ConnectionPage = () => {
  const { t, bridge, backends } = useServices()
  const { view, failed } = useGateways(bridge)
  const { action, run, busy, clear } = useGatewayAction()
  const [selected, setSelected] = useState<string | null>(null)
  const [cloud, browse] = useState(false)
  const [draft, setDraft] = useState<Draft | null>(null)
  const form = useRef<HTMLFieldSetElement>(null)
  if (failed) return <Note>{t.t('settings.connections.loadFailed')}</Note>
  if (!view) return <Note>{t.t('settings.gateway.loading')}</Note>
  if (view.override !== null)
    return (
      <Note>
        {t.t('settings.gateway.envOverrideTitle')} {t.t('settings.gateway.envOverrideDesc')}
      </Note>
    )
  const picked =
    view.connections.find(row => row.id === (selected ?? view.primary)) ??
    view.connections.find(row => row.id === view.primary)
  if (!picked) return <Note>{t.t('settings.connections.loadFailed')}</Note>
  const mode = draft?.kind ?? (cloud ? 'cloud' : picked.kind)
  const invalidPort =
    draft?.port !== undefined && (!Number.isInteger(draft.port) || draft.port < 1 || draft.port > 65535)
  const directory = mode === 'cloud' && !draft
  const matches = view.connections.filter(row => row.kind === mode)
  const edit = (row: SavedConnection | null, kind: Kind = 'remote') => {
    if (busy) return
    clear()
    browse(false)
    setDraft(editorFor(row?.kind ?? kind, row ?? undefined))
    requestAnimationFrame(() => form.current?.querySelector('input')?.focus())
  }
  const choose = (id: string | null) => {
    if (busy) return
    clear()
    setDraft(null)
    setSelected(id)
    browse(false)
  }
  const pick = (kind: Kind) => {
    if (busy) return
    if (kind === 'cloud') {
      choose(null)
      browse(true)
      return
    }
    const existing = view.connections.find(row => row.kind === kind)
    if (existing) choose(existing.id)
    else edit(null, kind)
  }
  const authorizeCloud = () =>
    run(async () => {
      if (view.cloud.signedIn) await bridge.invoke('cloud.signOut')
      else checked(await bridge.invoke('cloud.signIn'))
      return t.t(view.cloud.signedIn ? 'settings.gateway.signedOutTitle' : 'settings.gateway.signedIn')
    })
  const test = async () => {
    reachable(await bridge.invoke('connections.test', draft ? { draft } : { id: picked.id }))
    return t.t('settings.connections.testOk')
  }
  const save = (intent: 'save' | 'restart' | 'now') =>
    run(async () => {
      let id = picked.id
      if (draft !== null) {
        const oauth = draft.authMode === 'oauth'
        // Validate an active replacement before it can displace a working connection.
        if (!oauth && (intent !== 'save' || draft.id === view.active)) await test()
        const saved = checked(await bridge.invoke('connections.save', draft))
        id = saved.id
        setDraft(null)
        setSelected(id)
        const signedIn = saved.view.connections.find(row => row.id === id)?.signedIn
        if (oauth && !signedIn) checked(await bridge.invoke('connections.signIn', { id }))
        if (oauth && intent !== 'save') reachable(await bridge.invoke('connections.test', { id }))
      } else if (intent === 'now') await test()
      if (intent === 'save') return t.t('settings.gateway.savedTitle')
      const result = checked(await bridge.invoke('connections.setPrimary', { id, now: intent === 'now' }))
      if (intent === 'now' && result.view.generation === view.generation)
        await backends.reconnect(backends.home())
      return t.t(intent === 'restart' ? 'settings.gateway.savedMessage' : 'shell.gatewayMenu.connected')
    })
  return (
    <div className="s-stack">
      <section className="s-section">
        <div className="s-section-head">
          <h3>{t.t('settings.gateway.modeTitle')}</h3>
        </div>
        <div className="s-mode-cards">
          {(['cloud', 'remote', 'ssh', 'local'] as const).map(kind => (
            <button
              key={kind}
              aria-pressed={mode === kind}
              className="s-mode-card"
              data-mode={kind}
              onClick={() => pick(kind)}
              type="button"
            >
              <span aria-hidden className="s-mode-art" />
              <span className="s-block-title">
                {t.t(`settings.gateway.${kind}Title`)}
                {(kind === 'remote' || kind === 'ssh') && (
                  <span aria-hidden className="s-mode-help">
                    <IconHelpCircle size={14} />
                  </span>
                )}
              </span>{' '}
              <span className="s-mode-desc">{t.t(`settings.gateway.${kind}Desc`)}</span>
            </button>
          ))}
        </div>
      </section>
      {mode === 'cloud' && (
        <SettingRow
          label={view.cloud.portal}
          control={
            <Button disabled={busy} onClick={authorizeCloud}>
              {t.t(view.cloud.signedIn ? 'settings.gateway.signOut' : 'settings.gateway.signIn')}
            </Button>
          }
        />
      )}
      {directory && view.cloud.signedIn && <CloudMachines view={view} />}
      {directory && (
        <SettingRow
          label={t.t('settings.connections.kindCloud')}
          description={t.t('settings.connections.cloudAddHint')}
          control={
            <Button disabled={busy} onClick={() => edit(null, 'cloud')}>
              {t.t('settings.connections.addConnection')}
            </Button>
          }
        />
      )}
      {mode !== 'local' && !directory && !draft && (
        <SettingRow
          label={t.t('shell.gatewayMenu.gateway')}
          control={
            <>
              <Choice
                label={t.t('shell.gatewayMenu.gateway')}
                value={picked.id}
                options={matches.map(row => ({ label: row.label, value: row.id }))}
                onChange={choose}
              />
              <Button disabled={busy} onClick={() => edit(null, mode)}>
                {t.t('settings.connections.addConnection')}
              </Button>
            </>
          }
        />
      )}
      {draft && (
        <fieldset ref={form} className="gateway-editor" disabled={busy}>
          <GatewayEditor
            draft={draft}
            tokenSet={!!view.connections.find(row => row.id === draft.id && row.url === draft.url)?.tokenSet}
            storedHeaders={
              view.connections.find(row => row.id === draft.id && row.url === draft.url)?.headerNames ?? []
            }
            change={next => {
              if (busy) return
              clear()
              setDraft(next)
            }}
          />
        </fieldset>
      )}
      {invalidPort && (
        <div className="gateway-feedback" role="alert">
          Enter an SSH port between 1 and 65535.
        </div>
      )}
      <Feedback action={action} />
      {!directory && (
        <div className="s-toolbar s-mode-save gateway-tools">
          {draft && (
            <Button disabled={busy} onClick={() => choose(null)} tone="ghost">
              {t.t('common.cancel')}
            </Button>
          )}
          {mode !== 'local' && (
            <Button disabled={busy || invalidPort} onClick={() => run(test)}>
              {t.t('install.testConnection')}
            </Button>
          )}
          {draft && (
            <Button disabled={busy || invalidPort} onClick={() => save('save')}>
              {t.t('settings.connections.save')}
            </Button>
          )}
          {draft?.id === undefined && (
            <>
              <Button disabled={busy || invalidPort} onClick={() => save('restart')} tone="ghost">
                {t.t('settings.gateway.saveForRestart')}
              </Button>
              <Button disabled={busy || invalidPort} onClick={() => save('now')} size="sm" tone="primary">
                {t.t('settings.gateway.saveAndReconnect')}
              </Button>
            </>
          )}
        </div>
      )}
      {view.notices.map(notice => (
        <Note key={notice}>{notice}</Note>
      ))}
      {view.canRecover && (
        <SettingRow
          kind="gateway-recovery"
          label={t.t('settings.gateway.recoverGatewayTitle')}
          description={t.t('settings.gateway.recoverGatewayDesc')}
          control={
            <Button
              disabled={busy}
              onClick={() =>
                run(async () => {
                  const result = checked(await bridge.invoke('connections.recover'))
                  if (result.view.canRecover) throw new Error(t.t('settings.gateway.recoverGatewayLocked'))
                  return t.t('settings.gateway.savedTitle')
                })
              }
            >
              {t.t('common.retry')}
            </Button>
          }
        />
      )}
      <Registry view={view} edit={edit} />
      <SettingRow
        setting="gateway.diagnostics"
        control={
          <button
            className="s-button"
            data-tone="ghost"
            onClick={() => bridge.send('log.reveal')}
            type="button"
          >
            <IconFileText size={14} />
            {t.t('settings.gateway.openLogs')}
          </button>
        }
        description={t.t('settings.gateway.diagnosticsDesc')}
        label={t.t('settings.gateway.diagnostics')}
      />
    </div>
  )
}
