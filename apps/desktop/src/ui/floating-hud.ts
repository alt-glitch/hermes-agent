/**
 * The top-centre floating HUDs (the command palette, the session switcher), `main`'s
 * `app/floating-hud.ts`: pinned under the title bar, centred, a hairline and a soft shadow instead
 * of a dimming backdrop. Each caller adds its own z-index, width and overflow.
 */

/** Below ~44rem the surface drops under the title bar band so the field clears the window controls. */
export const HUD_POSITION =
  'fixed left-1/2 top-3 -translate-x-1/2 max-[44rem]:top-[calc(var(--titlebar-band-height)+0.375rem)]'

/**
 * The borderless-overlay surface. `no-drag`: the HUD overlaps the title bar's drag band, which wins
 * hit-testing over the DOM whatever the z-index, so without it the field would swallow clicks.
 */
export const HUD_SURFACE =
  'hermes-floating-surface rounded-xl border border-(--stroke-nous) bg-(--ui-chat-bubble-background) shadow-nous [-webkit-app-region:no-drag]'

/** One row and text size for both HUDs (two notches under `text-sm`). */
export const HUD_TEXT = 'text-xs'

/** A tight row rhythm; replaces the command item's own `px-2 py-1.5`. */
export const HUD_ITEM = 'gap-2 px-2 py-1'

/** Group headings as the sidebar's panel labels: brand-tinted, uppercase, tracked, no sticky bar. */
export const HUD_HEADING =
  '**:[[cmdk-group-heading]]:static **:[[cmdk-group-heading]]:bg-transparent **:[[cmdk-group-heading]]:px-2.5 **:[[cmdk-group-heading]]:pb-1 **:[[cmdk-group-heading]]:pt-2.5 **:[[cmdk-group-heading]]:text-[0.64rem] **:[[cmdk-group-heading]]:font-semibold **:[[cmdk-group-heading]]:uppercase **:[[cmdk-group-heading]]:tracking-[0.16em] **:[[cmdk-group-heading]]:text-(--theme-primary)'

/** A short note trailing a row's label (a version, a state): a suffix of the label, so closer. */
export const HUD_NOTE = '-ml-1'

/**
 * `muted`: a passive fact. `state`: what the row will change (a toggle's on/off), in the label's own
 * colour with a faint underline; it skips `truncate`, whose overflow would clip the underline.
 */
export const HUD_NOTE_VARIANT = {
  muted: 'truncate text-muted-foreground/80',
  state: 'shrink-0 underline decoration-current/50 underline-offset-2',
} as const
