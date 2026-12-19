/** Installs the Screen's packages on the agent's gateway host from the Screen pane (main's
 * plugins/hermes-bots/screen-install.tsx). The plan names the distro command; when sudo asks for a
 * password the person types it here once and it goes to the gateway with `display.install` only. The
 * pane reads the install's output until it ends, then the caller looks at the Screen again. */
import { useEffect, useRef, useState } from 'react'
import type { DisplayInstallPlan } from '@hermes/wire'

import { useServices } from '../app/services'
import { Codicon } from '../ui/icon'
import './screen-install.css'

const LOG_KEEP = 200
const POLL_MS = 1000

const describe = (error: unknown) => (error instanceof Error ? error.message : String(error))

type Phase = 'idle' | 'running' | 'failed'

export const ScreenInstall = ({
  profile,
  onInstalled,
}: {
  readonly profile: string
  readonly onInstalled: () => void
}) => {
  const { t, backends } = useServices()
  const [plan, setPlan] = useState<DisplayInstallPlan | null>(null)
  const [phase, setPhase] = useState<Phase>('idle')
  const [log, setLog] = useState<readonly string[]>([])
  const [error, setError] = useState('')
  const [password, setPassword] = useState('')
  const alive = useRef(true)
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    alive.current = true
    const load = async () => {
      try {
        const found = await (await backends.client(profile)).call('display.installPlan')
        if (!alive.current) return
        setPlan(found)
        if (found.running) setPhase('running')
      } catch (reason) {
        if (alive.current) setError(describe(reason))
      }
    }
    void load()
    return () => {
      alive.current = false
    }
  }, [backends, profile])

  // Follow the install while it runs: only new lines come back each read.
  useEffect(() => {
    if (phase !== 'running') return undefined
    let after = 0
    let timer: ReturnType<typeof setTimeout> | undefined
    let stopped = false
    const read = async () => {
      try {
        const client = await backends.client(profile)
        const progress = await client.call('display.installLog', { after })
        if (stopped) return
        after = progress.next
        if (progress.lines.length) setLog(previous => [...previous, ...progress.lines].slice(-LOG_KEEP))
        if (progress.running) {
          timer = setTimeout(() => void read(), POLL_MS)
        } else if (progress.code === 0) {
          setPhase('idle')
          onInstalled()
        } else {
          setPhase('failed')
          setError(
            t.t(
              progress.code === -1
                ? 'plugins.hermesBots.screen.installCancelled'
                : 'plugins.hermesBots.screen.installFailed',
            ),
          )
        }
      } catch (reason) {
        if (stopped) return
        setPhase('failed')
        setError(describe(reason))
      }
    }
    void read()
    return () => {
      stopped = true
      clearTimeout(timer)
    }
  }, [phase, backends, profile, onInstalled, t])

  useEffect(() => end.current?.scrollIntoView({ block: 'end' }), [log])

  const install = async () => {
    setError('')
    setLog([])
    try {
      const client = await backends.client(profile)
      await client.call('display.install', plan?.needs_password ? { password } : {})
      setPassword('')
      setPhase('running')
    } catch (reason) {
      setPhase('failed')
      setError(describe(reason))
    }
  }

  if (!plan) return error ? <p role="alert">{error}</p> : null
  const blocked = plan.refusal ?? (plan.command ? null : t.t('plugins.hermesBots.screen.noPackageManager'))
  const running = phase === 'running'
  return (
    <div className="screen-install">
      <strong>{t.t('plugins.hermesBots.screen.notInstalledTitle')}</strong>
      {plan.command && <code>{plan.command}</code>}
      {blocked ? (
        <p>{blocked}</p>
      ) : (
        <form
          onSubmit={event => {
            event.preventDefault()
            void install()
          }}
        >
          {plan.needs_password && (
            <input
              type="password"
              autoComplete="off"
              aria-label={t.t('prompts.sudoPlaceholder')}
              placeholder={t.t('prompts.sudoPlaceholder')}
              value={password}
              disabled={running}
              onChange={event => setPassword(event.target.value)}
            />
          )}
          <button type="submit" disabled={running || (plan.needs_password && !password)}>
            <Codicon name={running ? 'loading' : 'cloud-download'} />
            {t.t(running ? 'plugins.hermesBots.screen.installing' : 'plugins.hermesBots.screen.install')}
          </button>
        </form>
      )}
      {log.length > 0 && (
        <pre aria-label="Install output">
          {log.join('\n')}
          <div ref={end} />
        </pre>
      )}
      {error && <p role="alert">{error}</p>}
      {!blocked && <p>{t.t('plugins.hermesBots.screen.installHint')}</p>}
    </div>
  )
}
