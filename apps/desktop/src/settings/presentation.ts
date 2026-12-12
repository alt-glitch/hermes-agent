/** Preferences shared by every window, including those mounted before settings is opened. */
export const ACCENT_KEY = 'hermes.desktop.portalAccent.v1'
export const SIDEBAR_STYLE_KEY = 'hermes.desktop.portalSidebarStyle.v1'
export const ARTWORK_KEY = 'hermes.desktop.portalArtwork.v1'
export const BACKDROP_KEY = 'hermes.desktop.backdrop.v1'
export const SCALE_KEY = 'hermes.desktop.chat-text-scale.v1'
export const DIRECTION_KEY = 'hermes.desktop.textDirection'
export const REASONING_KEY = 'hermes.desktop.reasoning.collapsedByDefault'
export const SCALES = [90, 100, 110, 125, 150, 175] as const

/** Main stores whole percentages. Early builds wrote their decimal multipliers. */
export const chatScale = (raw: string | undefined) => {
  const n = Number(raw)
  const percent = n <= 2 ? Math.round(100 * n) : n
  return SCALES.find(step => step === percent) ?? 110
}

export const applyPresentation = (root: HTMLElement, values: Readonly<Record<string, string>>) => {
  const set = (name: string, value: string | undefined, choices: readonly string[]) => {
    if (value && choices.includes(value)) root.dataset[name] = value
    else delete root.dataset[name]
  }
  set('portalAccent', values[ACCENT_KEY], ['violet', 'pink', 'red', 'orange', 'yellow', 'green', 'cyan'])
  set('portalSidebar', values[SIDEBAR_STYLE_KEY], ['rows', 'slim'])
  set('portalArtwork', values[ARTWORK_KEY], ['ascend', 'vanilla'])
  set('backdrop', values[BACKDROP_KEY], ['true'])
  set('textDirection', values[DIRECTION_KEY], ['ltr', 'rtl'])
  const scale = chatScale(values[SCALE_KEY])
  root.style.setProperty('--chat-text-scale', String(scale / 100))
  root.style.setProperty('--chat-text-scale-relative', String(scale / 110))
  root.toggleAttribute('data-chat-scaled', scale !== 110)
}
