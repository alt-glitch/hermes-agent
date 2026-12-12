/** The same fields create or edit a saved gateway. Leaving the password empty
 * means “keep” only when the URL still names the same gateway. */
import type { ConnectionKind, SavedConnection } from '@hermes/desktop-ipc'
import { useEffect, useId, useState } from 'react'
import { useServices } from '../app/services'
import { Choice } from '../settings/controls'
import { Card, Note, Button } from '../settings/blocks'
import { SettingRow } from '../settings/row'
import type { Draft } from './use-gateways'

export const editorFor = (kind: ConnectionKind, saved?: SavedConnection): Draft => {
  const entry = { ...(saved ? { id: saved.id } : {}), kind, label: saved?.label ?? '' }
  if (kind === 'local') return entry
  if (kind === 'ssh') {
    const name = saved?.host ?? ''
    const host = name.includes(':') ? '[' + name + ']' : name
    return {
      ...entry,
      host: (saved?.user ? saved.user + '@' : '') + host + (saved?.port ? ':' + saved.port : ''),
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
  const { t, bridge } = useServices()
  const [hosts, setHosts] = useState<readonly string[]>([])
  const aliases = useId()
  const headers = draft.headers ?? []
  useEffect(() => {
    if (draft.kind === 'ssh') void bridge.invoke('connections.sshHosts').then(setHosts, () => undefined)
  }, [bridge, draft.kind])
  const field = (
    key: 'label' | 'host' | 'keyPath' | 'remoteHermesPath' | 'remoteProfile' | 'url' | 'token',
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
          list={key === 'host' ? aliases : undefined}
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
          {field(
            'host',
            t.t('settings.connections.sshHostTitle'),
            'user@host:22',
            t.t('settings.gateway.sshHostDesc'),
          )}
          <datalist id={aliases}>
            {hosts.map(host => (
              <option key={host} value={host} />
            ))}
          </datalist>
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
