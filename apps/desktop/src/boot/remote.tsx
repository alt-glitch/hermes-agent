/**
 * First run, "Connect to existing Hermes": a gateway URL and its session token (or its own
 * browser sign-in), tested once, then made the connection this app dials. Main re-dials on
 * `connections.setPrimary` and reports the backend ready, which ends the boot.
 */

import type { Bridge, GatewayAuthentication } from '@hermes/desktop-ipc'
import { ChevronLeft, Loader2 } from 'lucide-react'
import { useEffect, useState } from 'react'

import { checked, reachable, type Draft } from '../gateways/use-gateways'
import type { Translator } from '../i18n/load'
import { Button } from './button'
import { Surface } from './screens'

type Step =
  | { readonly kind: 'editing' }
  | { readonly kind: 'busy'; readonly what: 'test' | 'apply' | 'signin' }
  | { readonly kind: 'tested' | 'signed-in'; readonly message: string }
  | { readonly kind: 'refused'; readonly message: string }

const labelOf = (url: string): string => {
  try {
    return new URL(url).host || url
  } catch {
    return url
  }
}

export const RemoteSetup = ({
  t,
  bridge,
  onBack,
}: {
  readonly t: Translator
  readonly bridge: Bridge
  readonly onBack: () => void
}) => {
  const [url, setUrl] = useState('')
  const [token, setToken] = useState('')
  const [id, setId] = useState<string | null>(null)
  const [signedIn, setSignedIn] = useState(false)
  const [target, setTarget] = useState<{ address: string } | null>(null)
  const [result, setResult] = useState<{
    target: typeof target
    gateway: GatewayAuthentication | null
  } | null>(null)
  useEffect(() => {
    if (!target) return
    let active = true
    const discover = async () => {
      const gateway = await bridge.invoke('connections.authentication', target.address).catch(() => null)
      if (active) setResult({ target, gateway })
    }
    const timer = window.setTimeout(() => void discover(), 500)
    return () => {
      active = false
      window.clearTimeout(timer)
    }
  }, [bridge, target])
  const gateway = result?.target === target ? result.gateway : undefined
  const canSignIn = gateway && gateway.authMode !== 'token'
  const [step, setStep] = useState<Step>({ kind: 'editing' })
  const busy = step.kind === 'busy'

  const submit = async (what: 'test' | 'apply' | 'signin'): Promise<void> => {
    if (!gateway || busy || (what === 'apply' && step.kind !== 'tested')) return
    setStep({ kind: 'busy', what })
    try {
      const trimmed = gateway.baseUrl
      const oauth = what === 'signin' || (signedIn && !token.trim())
      const draft: Draft = {
        ...(id === null ? {} : { id }),
        kind: 'remote',
        label: labelOf(trimmed),
        url: trimmed,
        authMode: oauth ? 'oauth' : 'token',
        ...(oauth ? {} : { token: token.trim() }),
      }
      if (what === 'signin') {
        const saved = checked(await bridge.invoke('connections.save', draft))
        setId(saved.id)
        checked(await bridge.invoke('connections.signIn', { id: saved.id }))
        setToken('')
        setSignedIn(true)
        setStep({ kind: 'signed-in', message: t.t('install.authSignedIn') })
        return
      }
      // A test never writes the user's credential. Apply tests the current fields
      // too, so editing after a successful test cannot switch to a stale endpoint.
      reachable(await bridge.invoke('connections.test', { draft }))
      if (what === 'test') {
        setStep({
          kind: 'tested',
          message: t.t('install.testSucceeded', { baseUrl: trimmed, version: gateway.version ?? '' }),
        })
        return
      }
      const saved = checked(await bridge.invoke('connections.save', draft))
      setId(saved.id)
      checked(await bridge.invoke('connections.setPrimary', { id: saved.id }))
    } catch (error) {
      setStep({ kind: 'refused', message: error instanceof Error ? error.message : String(error) })
    }
  }

  const spin = (what: 'test' | 'apply' | 'signin') =>
    step.kind === 'busy' && step.what === what ? <Loader2 className="boot-spin" /> : null

  return (
    <Surface className="boot-dimmed">
      <div className="boot-card boot-remote">
        <button className="boot-back" disabled={busy} onClick={onBack} type="button">
          <ChevronLeft />
          {t.t('install.backToSetup')}
        </button>
        <h2 className="boot-title-lg">{t.t('install.remoteSetupTitle')}</h2>
        <p className="boot-description">{t.t('install.remoteSetupDesc')}</p>
        <label className="boot-field">
          <span className="boot-field-title">{t.t('install.remoteUrlTitle')}</span>
          <span className="boot-field-text">{t.t('install.remoteUrlDesc')}</span>
          <input
            autoComplete="off"
            disabled={busy}
            onChange={event => {
              if (url.trim() !== event.target.value.trim()) {
                setToken('')
                setId(null)
                setSignedIn(false)
                const address = event.target.value.trim()
                setTarget(address ? { address } : null)
              }
              setUrl(event.target.value)
              setStep({ kind: 'editing' })
            }}
            placeholder={t.t('install.remoteUrlPlaceholder')}
            value={url}
          />
        </label>
        {target && gateway === undefined && (
          <p role="status" className="boot-hint">
            <Loader2 className="boot-spin" />
            {t.t('install.probing')}
          </p>
        )}
        {gateway === null && (
          <p role="alert" className="boot-refused">
            {t.t('install.probeError')}
          </p>
        )}
        {gateway?.authMode === 'oauth' && !signedIn && (
          <p className="boot-hint">
            {t.t('install.authNeedsOauth', { provider: gateway.provider ?? t.t('install.identityProvider') })}
          </p>
        )}
        {gateway && gateway.authMode !== 'oauth' && (
          <label className="boot-field">
            <span className="boot-field-title">{t.t('install.tokenTitle')}</span>
            <span className="boot-field-text">{t.t('install.tokenDesc')}</span>
            <input
              autoComplete="off"
              disabled={busy}
              onChange={event => {
                setToken(event.target.value)
                setStep({ kind: 'editing' })
              }}
              placeholder={t.t('install.pasteSessionToken')}
              type="password"
              value={token}
            />
          </label>
        )}
        {(step.kind === 'tested' || step.kind === 'signed-in') && (
          <p className="boot-ok" role="status">
            {step.message}
          </p>
        )}
        {step.kind === 'refused' && (
          <p className="boot-refused" role="alert">
            {step.message}
          </p>
        )}
        <div className="boot-actions boot-remote-actions">
          {canSignIn && !signedIn && (token.trim() === '' || step.kind === 'refused') && (
            <Button disabled={busy} onClick={() => void submit('signin')} variant="secondary">
              {spin('signin')}
              {gateway.provider
                ? t.t('install.signInWith', { provider: gateway.provider })
                : t.t('install.signIn')}
            </Button>
          )}
          {gateway === null && target ? (
            <Button variant="secondary" onClick={() => setTarget({ address: target.address })}>
              {t.t('common.retry')}
            </Button>
          ) : (
            <Button
              disabled={!gateway || busy || (!token.trim() && !signedIn)}
              onClick={() => void submit('test')}
              variant="secondary"
            >
              {spin('test')}
              {t.t('install.testConnection')}
            </Button>
          )}
          <Button disabled={step.kind !== 'tested'} onClick={() => void submit('apply')}>
            {spin('apply')}
            {t.t('install.applyRemote')}
          </Button>
        </div>
      </div>
    </Surface>
  )
}
