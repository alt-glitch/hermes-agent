/**
 * Which permissions the app's own pages get (`guard.ts` installs it on the default session). Other
 * pages get none; in-app browser guests are `browser.ts`'s.
 *
 * As `main` (media-capture-permission.ts), with its fixes:
 * - capture: microphone and camera (47cb4ea1fe: a page's getUserMedia({video}) failed before the
 *   OS was asked). The OS's own capture permission still applies, so the user keeps a real
 *   allow/deny;
 * - a capture request with no media types is allowed: Windows often sends none, and its check
 *   handler asks for `audioCapture`/`videoCapture` with no details at all, so a strict check denied
 *   voice input there;
 * - `fullscreen` (request) and `automatic-fullscreen` (check) both, or the fullscreen button of a
 *   <video controls> does nothing (360c1ee836, dae4cacbcb);
 * - notifications and clipboard access for the app's own pages (the composer pastes images).
 */

const ALWAYS = new Set([
  'notifications',
  'clipboard-read',
  'clipboard-sanitized-write',
  'fullscreen',
  'automatic-fullscreen',
  'audioCapture',
  'videoCapture',
])

/** `mediaTypes`: what a `media` request asks for, when the platform says. */
export function pagePermission(permission: string, mediaTypes?: readonly string[]): boolean {
  if (ALWAYS.has(permission)) return true
  if (permission !== 'media') return false
  if (mediaTypes === undefined || mediaTypes.length === 0) return true
  return mediaTypes.includes('audio') || mediaTypes.includes('video')
}
