/** The same fields create or edit a saved gateway. Leaving the password empty
 * means “keep” only when the URL still names the same gateway. */
import type { ConnectionKind, SavedConnection, SshDefaults } from '@hermes/desktop-ipc'
import { useEffect, useEffectEvent, useState } from 'react'
import { useServices } from '../app/services'
import { Choice } from '../settings/controls'
import { Card, Note, Button } from '../settings/blocks'
import { SettingRow } from '../settings/row'
import type { Draft } from './use-gateways'

export const editorFor = (kind: ConnectionKind, saved?: SavedConnection): Draft => {
  const entry = { ...(saved ? { id: saved.id } : {}), kind, label: saved?.label ?? '' }
  if (kind === 'local') return entry
  if (kind === 'ssh') {
    return {
      ...entry,
      host: saved?.host ?? '',
      user: saved?.user ?? '',
      ...(saved?.port ? { port: saved.port } : {}),
      keyPath: saved?.keyPath ?? '',
      remoteHermesPath: saved?.remoteHermesPath ?? '',
      remoteProfile: saved?.remoteProfile ?? '',
    }
  }
  return {
    ...entry,
    url: saved?.url ?? '',
    headers: saved?.headerNames.map(name => ({ name, value: '' })) ?? [],
    authMode: saved?.authMode ?? (kind === 'cloud' ? 'oauth' : 'token'),
  }
}

const SshHost = ({ draft, change }: { draft: Draft; change: (draft: Draft) => void }) => {
  const { bridge, t } = useServices()
  const [hosts, setHosts] = useState<readonly string[]>([])
  const [custom, setCustom] = useState(false)
  const [resolve, setResolve] = useState<string | null>(null)
  const host = draft.host ?? ''
  useEffect(() => {
    // An unreadable ~/.ssh/config offers no host shortcuts; the address field still takes any host.
    void bridge.invoke('connections.sshHosts').then(setHosts, () => setHosts([]))
  }, [bridge])
  const apply = useEffectEvent((selected: string, defaults: SshDefaults) => {
    if (selected !== host) return
    change({
      ...draft,
      user: draft.user || defaults.user || '',
      keyPath: draft.keyPath || defaults.keyPath || '',
      ...(draft.port === undefined && defaults.port !== null ? { port: defaults.port } : {}),
    })
  })
  useEffect(() => {
    if (!resolve) return
    let active = true
    void bridge.invoke('connections.sshResolve', resolve).then(
      defaults => active && apply(resolve, defaults),
      () => undefined,
    )
    return () => {
      active = false
    }
  }, [bridge, resolve])
  const select = (next: string) => {
    if (next === host) return
    const replacement = {
      ...draft,
      host: next,
      user: '',
      keyPath: '',
      remoteHermesPath: '',
      remoteProfile: '',
    }
    delete replacement.port
    change(replacement)
  }
  if (hosts.length && !custom && (!host || hosts.includes(host))) {
    const title = t.t('settings.gateway.sshHostPickTitle')
    return (
      <SettingRow
        label={title}
        description={t.t('settings.gateway.sshHostPickDesc')}
        control={
          <Choice
            label={title}
            placeholder={t.t('settings.gateway.sshHostPick')}
            value={host}
            options={[
              ...hosts.map(value => ({ value, label: value })),
              { value: 'custom host', label: t.t('settings.gateway.sshHostCustom') },
            ]}
            onChange={value => {
              const next = value === 'custom host' ? '' : value
              setCustom(!next)
              select(next)
              setResolve(next)
            }}
          />
        }
      />
    )
  }
  const title = t.t('settings.connections.sshHostTitle')
  return (
    <SettingRow
      label={title}
      description={t.t('settings.gateway.sshHostDesc')}
      control={
        <input
          className="s-input"
          name="host"
          autoComplete="off"
          aria-label={title}
          value={host}
          placeholder="user@host:22"
          onChange={event => {
            setCustom(true)
            setResolve(null)
            select(event.currentTarget.value)
          }}
          onBlur={() => {
            if (!host.trim()) setCustom(false)
            else setResolve(host)
          }}
        />
      }
    />
  )
}

export const GatewayEditor = ({
  draft,
  change,
  tokenSet,
  storedHeaders,
}: {
  readonly draft: Draft
  readonly change: (draft: Draft) => void
  readonly tokenSet: boolean
  readonly storedHeaders: readonly string[]
}) => {
  const { t } = useServices()
  const headers = draft.headers ?? []
  const field = (
    key: 'label' | 'user' | 'keyPath' | 'remoteHermesPath' | 'remoteProfile' | 'url' | 'token',
    label: string,
    placeholder = '',
    description?: string,
  ) => (
    <SettingRow
      label={label}
      description={description}
      control={
        <input
          className="s-input"
          aria-label={label}
          name={key}
          autoComplete="off"
          type={key === 'token' ? 'password' : 'text'}
          value={draft[key] ?? ''}
          placeholder={placeholder}
          onChange={event => change({ ...draft, [key]: event.target.value })}
        />
      }
    />
  )
  return (
    <Card>
      {field('label', t.t('settings.connections.labelTitle'), t.t('settings.connections.labelPlaceholder'))}
      {draft.kind === 'ssh' && (
        <>
          <SshHost key={draft.id} draft={draft} change={change} />
          {field(
            'user',
            t.t('settings.gateway.sshUserTitle'),
            t.t('settings.gateway.sshUserPlaceholder'),
            t.t('settings.gateway.sshUserDesc'),
          )}
          <SettingRow
            label={t.t('settings.gateway.sshPortTitle')}
            description={t.t('settings.gateway.sshPortDesc')}
            control={
              <input
                className="s-input"
                type="number"
                min={1}
                max={65535}
                name="port"
                aria-label={t.t('settings.gateway.sshPortTitle')}
                placeholder="22"
                value={draft.port ?? ''}
                onChange={event => {
                  const next = { ...draft }
                  if (event.currentTarget.value) next.port = event.currentTarget.valueAsNumber
                  else delete next.port
                  change(next)
                }}
              />
            }
          />
          {field(
            'keyPath',
            t.t('settings.gateway.sshKeyTitle'),
            '~/.ssh/id_ed25519',
            t.t('settings.gateway.sshKeyDesc'),
          )}
          {field(
            'remoteHermesPath',
            t.t('settings.gateway.sshHermesPathTitle'),
            t.t('settings.gateway.sshHermesPathPlaceholder'),
            t.t('settings.gateway.sshHermesPathDesc'),
          )}
          {field('remoteProfile', 'Remote profile', 'default')}
          <Note>{t.t('settings.gateway.sshTrustHint')}</Note>
        </>
      )}
      {(draft.kind === 'remote' || draft.kind === 'cloud') && (
        <>
          {field('url', t.t('settings.connections.urlTitle'), t.t('install.remoteUrlPlaceholder'))}
          {draft.kind === 'remote' && (
            <SettingRow
              label={t.t('settings.gateway.authTitle')}
              control={
                <Choice
                  label={t.t('settings.gateway.authTitle')}
                  value={draft.authMode ?? 'token'}
                  options={[
                    { value: 'token', label: t.t('settings.gateway.tokenTitle') },
                    { value: 'oauth', label: 'OAuth' },
                  ]}
                  onChange={mode =>
                    change({ ...draft, token: '', authMode: mode === 'oauth' ? 'oauth' : 'token' })
                  }
                />
              }
            />
          )}
          {draft.authMode === 'token' &&
            field(
              'token',
              t.t('settings.gateway.tokenTitle'),
              t.t(tokenSet ? 'settings.connections.headerValueSaved' : 'settings.gateway.pasteSessionToken'),
            )}
          <SettingRow
            label={t.t('settings.connections.headersTitle')}
            control={
              <Button
                size="sm"
                onClick={() => change({ ...draft, headers: [...headers, { name: '', value: '' }] })}
              >
                {t.t('settings.connections.headerAdd')}
              </Button>
            }
          />
          {headers.map((header, index) => {
            const retained = storedHeaders.some(
              name => name.toLowerCase() === header.name.trim().toLowerCase(),
            )
            return (
              <div className="gateway-header" key={index}>
                <input
                  className="s-input"
                  aria-label={'Header name ' + (index + 1)}
                  placeholder="CF-Access-Client-Id"
                  autoComplete="off"
                  value={header.name}
                  name="headerName"
                  onChange={e =>
                    change({
                      ...draft,
                      headers: headers.with(index, { ...header, name: e.currentTarget.value }),
                    })
                  }
                />
                <input
                  className="s-input"
                  type="password"
                  aria-label={'Header value ' + (index + 1)}
                  autoComplete="new-password"
                  value={header.value}
                  name="headerValue"
                  placeholder={t.t(
                    retained
                      ? 'settings.connections.headerValueSaved'
                      : 'settings.connections.headerValuePlaceholder',
                  )}
                  onChange={e =>
                    change({
                      ...draft,
                      headers: headers.with(index, { ...header, value: e.currentTarget.value }),
                    })
                  }
                />
                <Button size="sm" onClick={() => change({ ...draft, headers: headers.toSpliced(index, 1) })}>
                  {t.t('settings.connections.headerRemove')}
                </Button>
              </div>
            )
          })}
        </>
      )}
    </Card>
  )
}
