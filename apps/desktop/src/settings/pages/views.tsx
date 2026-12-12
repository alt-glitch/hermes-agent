/**
 * Pages drawn by their own component rather than from config rows. A view gets the sub-page the
 * link named and the shell, and draws the same data in that shell's layout.
 */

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
  readonly shell: 'portal' | 'classic'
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
}

/** Pages only the portal draws its own way; the classic shell draws them from config rows. */
export const PORTAL_VIEWS: Partial<Record<SettingsTab, ComponentType<PageViewProps>>> = {
  'config:safety': SafetyPage,
  usage: UsagePage,
  system: SystemPage,
}
