/**
 * Pages drawn by their own component rather than from config rows. A view gets the sub-page the
 * link named and the shell, and draws the same data in that shell's layout.
 */

import type { ComponentType } from 'react'

import type { SettingsTab } from '../tabs'
import { AppearancePage } from './appearance'
import { KeybindsPage } from './keybinds'
import { KeysPage } from './keys'
import { ModelPage } from './model'
import { NotificationsPage } from './notifications'
import {
  AboutPage,
  BackupPage,
  BillingPage,
  PluginsPage,
  SessionsPage,
  VaultPage,
  WebAccessPage,
} from './simple'

export interface PageViewProps {
  readonly page: string | null
  readonly shell: 'portal' | 'classic'
}

export const PAGE_VIEWS: Partial<Record<SettingsTab, ComponentType<PageViewProps>>> = {
  'config:model': ModelPage,
  'config:appearance': AppearancePage,
  keys: KeysPage,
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
