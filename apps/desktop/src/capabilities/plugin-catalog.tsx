/** A catalogue offer's source and pinned commit, shown before anything is fetched: only a separate
 * review action asks the selected agent to fetch it. */
import type { PluginOffer } from '@hermes/wire'

import { useServices } from '../app/services'

export const PluginSource = ({ offer }: { readonly offer: PluginOffer }) => {
  const { t } = useServices()
  return (
    <div className="grid gap-2 text-xs select-text wrap-anywhere">
      <strong>
        {offer.title} · {offer.id} {offer.version}
      </strong>
      <p>{offer.description}</p>
      {offer.tools.length > 0 && (
        <div>
          {t.t('catalog.tools')} · {offer.tools.join(', ')}
        </div>
      )}
      {offer.repository ? (
        <>
          <div>
            {t.t('catalog.repository')} · {offer.repository}
            {offer.subdir && ' / ' + offer.subdir}
          </div>
          <div>
            {t.t('catalog.pinned')} · <code>{offer.ref}</code>
          </div>
          <p>
            Review downloads this revision to check the plugin manifest and compatibility. No plugin code runs
            during review.
          </p>
        </>
      ) : (
        <p>Included with Hermes. Review and installation work offline.</p>
      )}
    </div>
  )
}
