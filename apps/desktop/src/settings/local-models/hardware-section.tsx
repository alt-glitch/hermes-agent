/** What this machine can hold (main's `local-models-hardware-section.tsx`). */

import type { LocalHardware } from '@hermes/wire'
import { IconBolt, IconCpu, IconPackage } from '@tabler/icons-react'

import { useLocalModelsScope } from './context'
import { gbLabel } from './download-progress'
import { Pill, SectionFrame } from './frame'

export const LocalModelsHardwareSection = ({ hardware }: { readonly hardware: LocalHardware | null }) => {
  const { t } = useLocalModelsScope()
  return (
    <SectionFrame title={t.t('settings.localModels.hardwareTitle')}>
      {hardware ? (
        <div className="flex flex-wrap items-center gap-x-5 gap-y-1 py-1 global-settings-card-body text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
          {hardware.gpu && (
            <span className="inline-flex items-center gap-1.5">
              <IconBolt className="size-3.5" />
              {hardware.gpu.name}
            </span>
          )}
          <span className="inline-flex items-center gap-1.5">
            <IconCpu className="size-3.5" />
            {t.t('settings.localModels.vram', { label: gbLabel(hardware.vram_total_bytes) })}
          </span>
          <span className="inline-flex items-center gap-1.5">
            <IconPackage className="size-3.5" />
            {t.t('settings.localModels.ram', { label: gbLabel(hardware.ram_total_bytes) })}
          </span>
          {hardware.uma && <Pill>{t.t('settings.localModels.unifiedMemory')}</Pill>}
        </div>
      ) : (
        <p className="py-1 global-settings-card-body text-[length:var(--conversation-caption-font-size)] text-muted-foreground">
          {t.t('settings.localModels.hardwareLoading')}
        </p>
      )}
    </SectionFrame>
  )
}
