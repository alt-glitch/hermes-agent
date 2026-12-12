/** The original desktop plugin stored these keys without a suffix for the local gateway. */
export function boardKeys(connection: string) {
  const suffix = connection === 'local' ? '' : `.${connection}`
  return {
    selection: 'hermes.plugin.kanban.boardSlug' + suffix,
    pins: 'hermes.plugin.kanban.pinnedBoards' + suffix,
  }
}
