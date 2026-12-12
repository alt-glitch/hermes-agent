/** A manual setup pass never opens a chat. A provider handoff can outlive this window,
 * so keep the step with its agent, and re-check the route before marking it complete. */
import type { ModelChoice } from '@hermes/wire'
import { useEffect, useEffectEvent, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { DialogFrame } from '../menus/dialogs'
import { THEME_KEY } from '../panes/layout'
import { Button } from '../settings/blocks'
import { usePrefText } from '../settings/machine'
import { MetricsRow } from '../settings/pages/safety'
import { useConfigReady } from '../settings/fields'
import { RowSearch, SettingRow } from '../settings/row'
import { Startup } from '../settings/startup'
import './guide.css'

const Readiness = ({ profile, finish }: { readonly profile: string; readonly finish: () => void }) => {
  const { backends, navigate, t } = useServices()
  const [result, setResult] = useState<ModelChoice | null>(null)
  const [failed, setFailed] = useState<string | null>(null)
  const onFinish = useEffectEvent(finish)
  const [request, setRequest] = useState<'check' | 'finish' | null>('check')
  useEffect(() => {
    if (!request) return
    let live = true
    setFailed(null)
    const check = async () => {
      try {
        const client = await backends.client(profile)
        const { choice } = await client.call('setup.runtime_check', {})
        if (!live) return
        setResult(choice)
        if (choice && request === 'finish') onFinish()
      } catch (error) {
        if (!live) return
        setResult(null)
        setFailed(error instanceof Error ? error.message : String(error))
      } finally {
        if (live) setRequest(null)
      }
    }
    void check()
    return () => {
      live = false
    }
  }, [backends, profile, request])
  const busy = request !== null
  return (
    <>
      <h3>{t.t('firstRun.guide.model')}</h3>
      <p role="status">
        {busy
          ? t.t('firstRun.guide.checking')
          : result
            ? t.t('firstRun.guide.ready')
            : t.t('firstRun.guide.providerNeeded')}
      </p>
      {!busy && result && <p>{[result.provider, result.model].filter(Boolean).join(' / ')}</p>}
      {failed && <span role="alert">{failed}</span>}
      <div className="s-actions">
        <Button
          onClick={() =>
            navigate({
              kind: 'page',
              page: 'settings',
              query: { tab: 'providers', agentProfile: profile, connection: backends.connection },
            })
          }
        >
          {t.t('firstRun.guide.providers')}
        </Button>
        <Button disabled={busy} onClick={() => setRequest('check')}>
          {t.t('firstRun.guide.check')}
        </Button>
        <Button tone="primary" disabled={busy || !result} onClick={() => setRequest('finish')}>
          {t.t('firstRun.guide.finish')}
        </Button>
      </div>
    </>
  )
}

const Guide = ({ profile, resume }: { readonly profile: string; readonly resume: boolean }) => {
  const { t, backends, settings, writePrefs } = useServices()
  const key = 'hermes.desktop.setupGuide.v1.' + JSON.stringify([backends.connection, profile])
  const ready = useConfigReady(profile)
  const [saved] = usePrefText(key, '')
  const [theme, changeTheme] = usePrefText(THEME_KEY, 'system')
  const [open, show] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [writing, setWriting] = useState(false)
  const step = saved === 'model' ? 'model' : 'preferences'
  const next = async (value: 'preferences' | 'model' | null) => {
    if (writing) return
    setWriting(true)
    setError(null)
    try {
      await writePrefs({ [key]: value })
      show(value !== null)
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : String(reason))
    } finally {
      setWriting(false)
    }
  }
  if (resume && !saved) return null
  const button = (
    <Button
      onClick={() => {
        settings.open(profile)
        void next(step)
      }}
      disabled={writing}
    >
      {t.t(saved ? 'firstRun.guide.resume' : 'firstRun.rerun.action')}
    </Button>
  )
  return (
    <>
      {resume ? (
        button
      ) : (
        <SettingRow
          control={button}
          description={t.t('firstRun.guide.intro')}
          label={t.t('firstRun.rerun.title')}
        />
      )}
      {!open && error && <p role="alert">{error}</p>}
      <RowSearch value="">
        <DialogFrame
          open={open}
          onOpenChange={show}
          title={t.t('firstRun.guide.title')}
          description={t.t('firstRun.guide.intro')}
        >
          <div className="setup-guide" data-step={step}>
            {step === 'preferences' ? (
              <>
                <h3>{t.t('firstRun.guide.appearance')}</h3>
                <div className="s-segments">
                  {(['system', 'light', 'dark'] as const).map(mode => (
                    <button
                      type="button"
                      className="s-segment"
                      key={mode}
                      aria-pressed={mode === theme}
                      onClick={() => changeTheme(mode)}
                    >
                      {t.t(`settings.modeOptions.${mode}.label`)}
                    </button>
                  ))}
                </div>
                <Startup />
                <p>{t.t('firstRun.guide.privacy')}</p>
                {ready && <MetricsRow />}
              </>
            ) : (
              <Readiness profile={profile} finish={() => void next(null)} />
            )}
            {error && <p role="alert">{error}</p>}
            <div className="s-actions">
              <Button disabled={writing} tone="ghost" onClick={() => void next(null)}>
                {t.t('firstRun.guide.skip')}
              </Button>
              {step === 'model' ? (
                <Button disabled={writing} onClick={() => void next('preferences')}>
                  {t.t('firstRun.guide.back')}
                </Button>
              ) : (
                <Button disabled={writing} tone="primary" onClick={() => void next('model')}>
                  {t.t('common.continue')}
                </Button>
              )}
            </div>
          </div>
        </DialogFrame>
      </RowSearch>
    </>
  )
}

export const SetupGuide = ({ resume = false }: { readonly resume?: boolean }) => {
  const { settings } = useServices()
  const profile = useStore(settings.scope)
  return <Guide key={profile} profile={profile} resume={resume} />
}
