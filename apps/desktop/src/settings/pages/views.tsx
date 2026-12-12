/** Settings tabs with their own views receive the requested subpage. */

import type { ComponentType } from 'react'

import type { SettingsTab } from '../tabs'
import { VaultPage } from './vault'
import { BillingPage } from './billing'
import { AppearancePage } from './appearance'
import { KeybindsPage } from './keybinds'
import { KeysPage } from './keys'
import { AdvancedPage } from './advanced'
import { GatewayPage } from './connections'
import { ProvidersPage } from './providers'
import { ModelPage } from './model'
import { SafetyPage } from './safety'
import { SystemPage } from './system'
import { UsagePage } from './usage'
import { NotificationsPage } from './notifications'
import { AboutPage, BackupPage, PluginsPage, SessionsPage, WebAccessPage } from './simple'

export interface PageViewProps {
  readonly page: string | null
}

export const PAGE_VIEWS: Partial<Record<SettingsTab, ComponentType<PageViewProps>>> = {
  'config:model': ModelPage,
  'config:appearance': AppearancePage,
  'config:advanced': AdvancedPage,
  keys: KeysPage,
  providers: ProvidersPage,
  gateway: GatewayPage,
  keybinds: KeybindsPage,
  notifications: NotificationsPage,
  about: AboutPage,
  backup: BackupPage,
  billing: BillingPage,
  plugins: PluginsPage,
  vault: VaultPage,
  'web-access': WebAccessPage,
  sessions: SessionsPage,
  'config:safety': SafetyPage,
  usage: UsagePage,
  system: SystemPage,
}
