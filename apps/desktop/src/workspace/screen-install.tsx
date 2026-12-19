/** Installs the Screen's packages on the agent's gateway host from the Screen pane (main's
 * plugins/hermes-bots/screen-install.tsx). The plan names the distro command; when sudo asks for a
 * password the person types it here once and it goes to the gateway with `display.install` only. The
 * pane reads the install's output until it ends, then the caller looks at the Screen again. */
import { useEffect, useRef, useState } from 'react'

import { useServices } from '../app/services'
import { useStore } from '../core/react'
import { Codicon } from '../ui/icon'
import { screenInstall } from './screen-install-store'
import './screen-install.css'

export const ScreenInstall = ({
  profile,
  onInstalled,
}: {
  readonly profile: string
  readonly onInstalled: () => void
}) => {
  const { t, backends } = useServices()
  const [install] = useState(() => screenInstall(() => backends.client(profile), onInstalled))
  const { plan, phase, log, code, error } = useStore(install.view)
  const [password, setPassword] = useState('')
  const end = useRef<HTMLDivElement>(null)

  useEffect(() => {
    void install.load()
    return install.dispose
  }, [install])
  useEffect(() => end.current?.scrollIntoView({ block: 'end' }), [log])

  if (!plan) return error ? <p role="alert">{error}</p> : null
  const blocked = plan.refusal ?? (plan.command ? null : t.t('plugins.hermesBots.screen.noPackageManager'))
  const running = phase === 'running'
  const failure =
    error ||
    (phase === 'failed'
      ? t.t(
          code === -1
            ? 'plugins.hermesBots.screen.installCancelled'
            : 'plugins.hermesBots.screen.installFailed',
        )
      : '')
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
            void install.install(password).then(() => setPassword(''))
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
      {failure && <p role="alert">{failure}</p>}
      {!blocked && <p>{t.t('plugins.hermesBots.screen.installHint')}</p>}
    </div>
  )
}
