/** Section order and empty headings belong to this desktop. Each profile
 * carries its own membership so two machines can share the same grouping. */
import { isJsonArray, isJsonObject, parseJson, type AgentSection, type Profile } from '@hermes/wire'

export const sectionsKey = (connection: string) =>
  'hermes.plugin.hermes-bots.bot-sections-v1' + (connection === 'local' ? '' : '.' + connection)

// Main's plugin storage remains readable. New edits belong to the desktop
// preference namespace so they can be shared between windows.
export const sectionsPreference = (connection: string) => 'hermes.desktop.agentSections.v1.' + connection

export function rosterSections(raw: string | null, profiles: readonly Profile[]): AgentSection[] {
  const saved = parseJson(raw ?? '')
  const headings = new Map<string, string>()
  if (isJsonArray(saved)) {
    for (const row of saved) {
      if (!isJsonObject(row)) continue
      const id = typeof row['id'] === 'string' ? row['id'].trim() : ''
      const name = typeof row['name'] === 'string' ? row['name'].trim() : ''
      if (id && name && !headings.has(id)) headings.set(id, name)
    }
  }
  // Adopt a rename only when every named member agrees. Mixed names can
  // appear while another desktop is part way through updating the members.
  const names = new Map<string, Set<string>>()
  for (const { section } of profiles) {
    if (!section?.id || !section.name) continue
    const known = names.get(section.id) ?? new Set<string>()
    known.add(section.name)
    names.set(section.id, known)
    if (!headings.has(section.id)) headings.set(section.id, section.name)
  }
  return Array.from(headings, ([id, name]) => {
    const members = names.get(id)
    return { id, name: members?.size === 1 ? (Array.from(members)[0] ?? name) : name }
  })
}

export function sectionGroups<T>(
  items: readonly T[],
  sections: readonly AgentSection[],
  profileFor: (item: T) => Profile | undefined,
): Array<{ section: AgentSection | null; items: T[] }> {
  const groups = new Map(sections.map(section => [section.id, { section, items: new Array<T>() }]))
  const loose: T[] = []
  for (const item of items) {
    const group = groups.get(profileFor(item)?.section?.id ?? '')
    if (group) group.items.push(item)
    else loose.push(item)
  }
  return [...groups.values(), { section: null, items: loose }]
}
