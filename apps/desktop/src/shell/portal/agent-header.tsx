/** Keep roster recovery available even if there are no agent rows. */
import { useServices } from '../../app/services'
import { useStore } from '../../core/react'
import { useCommands } from '../../commands/commands'
import { Button } from '../../ui/button'
import { Codicon } from '../../ui/icon'

export const AgentHeader = ({ searching }: { readonly searching: boolean }) => {
  const { profiles, backends, t } = useServices()
  const { bots } = useCommands()
  const roster = useStore(profiles.state)
  return (
    <>
      <div className="portal-section-header">
        <span>{t.t('simplifiedAgents.agents')}</span>
        {!searching && roster.value && (
          <button
            aria-label={t.t('plugins.hermesBots.group.newTitle')}
            className="portal-icon-button group-create"
            onClick={() => bots.group()}
            type="button"
          >
            <Codicon name="comment-discussion" />
          </button>
        )}
      </div>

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
