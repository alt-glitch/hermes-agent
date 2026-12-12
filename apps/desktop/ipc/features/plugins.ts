/** A desktop module is a local app resource. Never accept a renderer-provided
 * path or backend profile for uninstall. */
import { invoke, out } from '../define.ts'
import * as s from '../schema.ts'

export const PLUGIN_ID = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,95}$/
export const MODULE_SHA256 = /^[a-f0-9]{64}$/
export const pluginReviewKey = (id: string) => 'hermes.desktop.plugin.approved.v1/' + id

export const desktopPluginChannels = {
  'desktopPlugins.remove': invoke(
    s.object({ id: s.string({ pattern: PLUGIN_ID }), digest: s.string({ pattern: MODULE_SHA256 }) }),
    out<boolean>(),
  ),
}
