/**
 * First run, "Connect to existing Hermes": a gateway URL and its session token (or its own
 * browser sign-in), tested once, then made the connection this app dials. Main re-dials on
 * `connections.setPrimary` and reports the backend ready, which ends the boot.
 */

import type { Bridge } from '@hermes/desktop-ipc'
import { ChevronLeft, Loader2 } from 'lucide-react'
import { useState } from 'react'

import type { Translator } from '../i18n/load'
import { Button } from './button'
import { Surface } from './screens'

type Step =
  | { readonly kind: 'editing' }
  | { readonly kind: 'busy'; readonly what: 'test' | 'apply' | 'signin' }
  | { readonly kind: 'tested'; readonly message: string }
  | { readonly kind: 'refused'; readonly message: string; readonly signIn: boolean }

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
  const [step, setStep] = useState<Step>({ kind: 'editing' })
  const busy = step.kind === 'busy'

  /** Saves the form as a remote connection (editing the one saved before) and returns its id. */
  const save = async (oauth: boolean): Promise<string | null> => {
    const trimmed = url.trim()
    if (trimmed === '') {
      setStep({ kind: 'refused', message: t.t('install.enterUrlFirst'), signIn: false })
      return null
    }
    const result = await bridge.invoke('connections.save', {
      ...(id === null ? {} : { id: id as never }),
      kind: 'remote',
      label: labelOf(trimmed),
      url: trimmed,
      authMode: oauth ? 'oauth' : 'token',
      ...(token.trim() === '' ? {} : { token: token.trim() }),
    })
    if (!result.ok) {
      setStep({ kind: 'refused', message: result.message, signIn: false })
      return null
    }
    setId(result.id)
    return result.id
  }

  const test = async (): Promise<void> => {
    setStep({ kind: 'busy', what: 'test' })
    const saved = await save(false)
    if (saved === null) return
    const result = await bridge.invoke('connections.test', { id: saved as never })
    if (result.ok) {
      setStep({
        kind: 'tested',
        message: t.t('install.testSucceeded', { baseUrl: url.trim(), version: 'empty' }),
      })
      return
    }
    const signIn = result.failure.kind === 'unauthorized' || result.failure.kind === 'reauth'
    setStep({ kind: 'refused', message: result.failure.message || t.t('install.probeError'), signIn })
  }

  const signIn = async (): Promise<void> => {
    setStep({ kind: 'busy', what: 'signin' })
    const saved = await save(true)
    if (saved === null) return
    const result = await bridge.invoke('connections.signIn', { id: saved as never })
    if (result.ok) setStep({ kind: 'tested', message: t.t('install.authSignedIn') })
    else
      setStep({
        kind: 'refused',
        message: result.cancelled ? t.t('install.signInIncomplete') : result.message,
        signIn: true,
      })
  }

  const apply = async (): Promise<void> => {
    setStep({ kind: 'busy', what: 'apply' })
    const saved = id ?? (await save(false))
    if (saved === null) return
    const result = await bridge.invoke('connections.setPrimary', { id: saved as never })
    if (!result.ok) setStep({ kind: 'refused', message: result.message, signIn: false })
  }

  const spin = (what: 'test' | 'apply' | 'signin') =>
    step.kind === 'busy' && step.what === what ? <Loader2 className="boot-spin" /> : null

  return (
    <Surface className="boot-dimmed">
      <div className="boot-card boot-remote">
        <button className="boot-back" onClick={onBack} type="button">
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
            onChange={event => {
              setUrl(event.target.value)
              setStep({ kind: 'editing' })
            }}
            placeholder={t.t('install.remoteUrlPlaceholder')}
            value={url}
          />
        </label>
        <label className="boot-field">
          <span className="boot-field-title">{t.t('install.tokenTitle')}</span>
          <span className="boot-field-text">{t.t('install.tokenDesc')}</span>
          <input
            autoComplete="off"
            onChange={event => setToken(event.target.value)}
            placeholder={t.t('install.pasteSessionToken')}
            type="password"
            value={token}
          />
        </label>
        {step.kind === 'tested' && (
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
          {step.kind === 'refused' && step.signIn && (
            <Button disabled={busy} onClick={() => void signIn()} variant="secondary">
              {spin('signin')}
              {t.t('install.signIn')}
            </Button>
          )}
          <Button disabled={busy} onClick={() => void test()} variant="secondary">
            {spin('test')}
            {t.t('install.testConnection')}
          </Button>
          <Button disabled={busy} onClick={() => void apply()}>
            {spin('apply')}
            {t.t('install.applyRemote')}
          </Button>
        </div>
      </div>
    </Surface>
  )
}
