# desktop-main-browser: the in-app browser's main-process side, and mouse back/forward

Helper of `desktop-main`. Worktree `/home/dev/workspaces/_refs/wt2/desktop-main-browser`, branch
`rw/desktop-main-browser` (from `rw/desktop-main` at 3848fd073a). Budget about 700 source lines.

## Interface (what the renderer lead codes against)

| Name | What |
|---|---|
| `browserPartition(profile: ProfileId \| null): string` (`@hermes/desktop-ipc`) | the `partition` attribute a `<webview>` must carry: `persist:hermes-preview` for the default profile, `persist:hermes-preview-<profile>` otherwise (main's on-disk jar names, so existing in-app sign-ins keep working) |
| push `browser.navigate` `{ direction: 'back' \| 'forward', guest: number \| null }` | a mouse back/forward button (Windows, Linux) or a horizontal three-finger swipe (macOS) on this window; `guest` is the webContents id of the `<webview>` holding focus in this window (`webview.getWebContentsId()`), else null |
| invoke `browser.capture` `{ guest, rect? }` -> PNG data URL | an image of one of the caller's own guests (`guest` = its webContents id); `rect` in CSS pixels of the guest's viewport; refused for another window's guest |

## Restatement (before code)

The chat's preview pane and the browser pop-out show web pages in a `<webview>` that the renderer
creates. Today every window is built with `webviewTag: false`, and the guard refuses every attach,
so no page can be shown. This slice makes main allow `<webview>` in the four app windows (main,
session, instance, browser) and makes every attach safe whatever the page asked for: main
replaces the guest's web preferences with one fixed set (our guest preload only, sandbox,
context isolation, no Node, web security on, no popups, no nested webviews) and accepts only an
`http:`, `https:` or `file:` source (or none) in a partition of the preview family. A guest can
never open an Electron window; a trusted click on a `target="_blank"` link goes to the system
browser through the same external-URL rule as `shell.openExternal` (http, https, mailto). Mouse
back/forward buttons and the macOS swipe are claimed in main, so the app shell's own history never
moves, and pushed to the window as `browser.navigate`; the renderer decides which pane walks.
Inputs: attach requests (params, preferences) from our renderer, native input events, guest
clicks. State: which guests main hardened (a WeakSet), which partitions got their permission
policy. Must never: give a guest Node, a preload of its choosing, a popup, our app's session, or
a way to make the OS open a non-web URL. Hard part: Electron's attach event is mutate-in-place
on an object built from the page's attributes, so the safe shape is "wipe, then assign a fixed
set", not "patch the dangerous keys"; and a guest's input never reaches the host page, so the
host cannot tell which pane the user is in without main telling it.

## References read

- `main`: `electron/main.ts` `installBrowserNavGestures` (~6009), `sendPreviewNavCommand`,
  `installPreviewGuestPreload` (~11475); `preview-guest-throttle.ts` (partition family,
  attach prefs, activity leases), `preview-guest-preload*.ts`, `preview-guest-offscreen.ts`,
  `preview-guest-escape.ts`, `preview-capture.ts`, `preview-url-target.ts`, `preview-reach.ts`;
  renderer `src/app/chat/right-rail/preview-pane.tsx` (~1080, how it builds the webview).
  Intent from `git log`: ccabff8976 (gestures act on the page the user is in; main is the only
  party that sees guest focus), 3cb409bed8 (never act on a hidden session's guest), b08ec00a70 +
  408f5b7802 (a guest preload forwards a *trusted* `_blank` click, because without `allowpopups`
  Chromium drops the popup before any handler), 77ca6a6d12 (GHSA-9f4c-93c8-jc8g: never open a URL
  as a side effect of `setWindowOpenHandler`), d2b9a49e63 (a fullscreened guest must always have
  an exit: Esc leaves the host's fullscreen).
- Electron docs: `docs/api/webview-tag.md` (attributes, `partition`, `allowpopups`,
  `getWebContentsId`), `docs/api/web-contents.md` (`will-attach-webview`: both objects are
  mutable; preventDefault destroys the guest), `docs/tutorial/security.md` #5 (permission handler
  on every session showing remote content), #11, #12 (verify webview options in main), #13-15.
  Electron source `lib/browser/guest-view-manager.ts` (`makeWebPreferences`: the page's
  attributes become the preferences; `disablePopups: !allowpopups`; contextIsolation, sandbox,
  nodeIntegration are inherited from a hardened host before the event) and
  `shell/browser/native_window_views.cc` (Linux emits `app-command` from mouse buttons 8/9 in
  a pre-target handler, so it fires wherever focus is).
- deepseek-harness `apps/desktop/src/browser-guests.ts`: took "delete every preference key,
  then assign one fixed set" and refusing nested webviews in guests; rejected its lease/about:blank
  handshake (our renderer is the trusted embedder; a lease adds a protocol for no user gain) and
  its blanket permission/download denial (would break video fullscreen, which d2b9a49e63 keeps).

## Decisions

- Guest preload, kept from main: only the trusted primary-button `_blank` link click, sent to
  main (not to the host page): main applies the external-URL rule and opens it. Users notice it
  (Streamlit's "Ask Google", any `target=_blank` link did nothing before b08ec00a70). Not kept:
  nothing is exposed in the page's world (main exposed nothing either); a guest `window.open`
  stays blocked (main's choice: hooking it needs the page's world).
- Gestures: main does not walk the guest's history itself (main did, then had to add a
  hidden-guest registry, 3cb409bed8). It pushes the direction plus the focused guest's id to that
  window; the renderer knows which pane is visible and acts. The window the input arrived on gets
  the push (main always sent to the main window).
- Permissions in the preview partitions: Electron's default, as in `main` (every request granted
  silently: camera, microphone, location, notifications, launching external apps such as
  `zoommtg:`). Narrowing them would take away something a previewed page can do with `main`
  (a regression without the operator), so it is not done. **Operator decision wanted:** the
  security tutorial (#5) asks for a handler; the choice is a deny list (regression) or a
  per-origin prompt (new UI). First tried: allow only fullscreen and clipboard writes; reverted.
- Partition: an attach outside the preview family (or with none, which would share the app's own
  session) is refused and logged, not coerced, so a renderer bug shows.
- Esc in a guest while its window is fullscreen leaves fullscreen (d2b9a49e63's first layer).
- The `guard.ts` rules (no navigation away, window-open to the system browser) no longer apply
  to guests: a guest is a browser and navigates; its window-open is a plain deny (no side effect).
  The attach refusal moved from `guard.ts` to `browser.ts`, which refuses every host that is not
  an app window showing our page (overlays, sign-in windows, guests).
- Found while testing (Electron 44, Linux): `app-command` cannot be cancelled on Linux, and
  Chromium walks the *page's* history on mouse buttons 8/9 by itself, so without a claim the
  app page went from `#two` to `#one` on every back press (evidence: `broken/no-claim.log`).
  The claim is `before-mouse-event` with button `back`/`forward` on our windows and guests.
  `webContents.getFocusedWebContents()` returns a guest whenever its window is focused (a
  guest's `isFocused()` follows the window), which is how `main` misrouted gestures to hidden
  guests (3cb409bed8); a guest holding the keyboard is the one with a non-null `focusedFrame`.

## Slices

1. [x] Webview allowed in app windows, attach hardening, guest preload, external links,
   gestures push, page capture. Judge: `tests/e2e/browser.test.ts` (6 tests), the whole e2e
   suite. 1587b8a619, then the permission revert (see Decisions).
2. Not built: link titles and favicons (`link-metadata.ts` and its guards, about 1,500 lines in
   main: a curl tier, a hidden title window, SSRF guards, auth-wall detection, redirect limits;
   a partial copy would ship the fetcher without its guards, so it is its own slice), remote
   loopback reach (`preview-reach.ts`, needs the SSH connection's forwarder), guest activity
   leases and script execution (`preview-guest-throttle.ts`, used by plugin scripts and
   annotate), the close-preview chord (Ctrl/Cmd+Shift+W inside a guest), the `--close-preview`
   flag and `hermes://close-preview`, the 0.0.0.0 -> 127.0.0.1 source rewrite
   (`preview-url-target.ts`, renderer-side), mouse back/forward on macOS (main had swipe only),
   sign-in import (out of scope).

## Log

- Baseline e2e at 3848fd073a: 164 pass, 0 fail (169 tests, 10 files).
- Slice 1: e2e 172 pass, 0 fail (177 tests, 11 files); property + integration 122 pass, 1 skip.
  Source lines: +347 -12 (main/browser.ts 215, preload/guest.ts 41, guest-channel 2,
  ipc/features/browser.ts 56, the rest small edits); tests +280 -3.
- Broken variants (run at 1587b8a619), each failing `browser.test.ts`, kept with their diff and test output in
  `_refs/tmp/desktop-main-browser/broken/` (`run.py` reapplies them): page-preload (the page's
  own preload runs: `window.evil` defined, our link handoff gone), node (`require`, `process`
  defined), popups (`window.open` returns a Window), web-security (cross-origin read succeeds),
  any-source (a `data:` guest appears), any-partition (3 guests instead of refusals), no-claim
  (app page history moves `#two` -> `#one`), no-push (no `browser.navigate`), focus-by-isFocused
  (push names a guest while the app page has the keyboard), untrusted-click (a scripted
  `click()` opens the system browser).
