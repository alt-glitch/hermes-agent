/** Keep roster recovery available even if there are no agent rows. */
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { useCommands } from '../../commands/commands'
import { Button } from '../../ui/button'
import { PixelIcon } from '../../ui/pixel-icon'
import { SectionHeader } from './section-header'

export const AgentHeader = ({
  searching,
  count,
}: {
  readonly searching: boolean
  readonly count: number
}) => {
  const { profiles, backends, t, features } = useServices()
  const { bots } = useCommands()
  const roster = useStore(profiles.state)
  // New group chat belongs to Agents (Bot Mode): hidden while the Market's switch has it off.
  const botMode = useStore(features.state, state => state['hermes-bots'])
  return (
    <>
      <SectionHeader
        action={
          !searching &&
          botMode &&
          roster.value && (
            <Button
              aria-label={t.t('plugins.hermesBots.group.newTitle')}
              className="portal-section-action group-create"
              onClick={() => bots.group()}
              size="icon-xs"
              title={t.t('plugins.hermesBots.group.newTitle')}
              variant="ghost"
            >
              <PixelIcon name="message-plus" />
            </Button>
          )
        }
        count={count}
        label={t.t('simplifiedAgents.agents')}
      />

      {roster.status === 'failed' && (
        <div role="alert" className="portal-sidebar-empty">
          {t.t('profiles.failedLoad')}{' '}
          <Button variant="link" size="inline" onClick={() => void profiles.load(backends.home())}>
            {t.t('common.retry')}
          </Button>
        </div>
      )}
      {roster.status === 'loading' && !roster.value && (
        <div className="portal-sidebar-empty" role="status">
          {t.t('common.loading')}
        </div>
      )}
    </>
  )
}
