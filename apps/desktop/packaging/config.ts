/**
 * The electron-builder configuration for one build, as data: macOS DMG + zip (hardened runtime,
 * entitlements, notarized after signing), Windows MSIX (x64 and arm64), Linux AppImage (deb and
 * rpm on request). Names and ids come from the build identity; update feeds from `feed.ts`.
 *
 * The main process and preload are already bundled into `dist/`, so the package carries no
 * node_modules, and `dist/**` stays unpacked because the `hermes` CLI reads the renderer there
 * and the terminal's native binding (`dist/native/node-pty`) cannot load from the archive.
 */

import type { Configuration } from 'electron-builder'
import { darwinFeed, feedChannelOf, linuxFeed } from './feed.ts'
import type { BuildIdentity } from './identity.ts'

export type UpdateMechanism = 'self' | 'microsoft-store' | 'app-installer' | 'electron-updater' | 'external'

/** Which updater a build uses: the same table `main` stamps, which the `hermes` CLI reads. */
export function updateMechanism(
  identity: BuildIdentity,
  platform: NodeJS.Platform,
  commitBuild: boolean,
): UpdateMechanism {
  if (commitBuild) return 'external'
  switch (identity.variant) {
    case '':
      return 'self'
    case 'store':
      return 'microsoft-store'
    case 'bundled':
      return platform === 'win32'
        ? 'app-installer'
        : platform === 'darwin' || platform === 'linux'
          ? 'electron-updater'
          : 'external'
    case 'light':
      return platform === 'darwin' ? 'electron-updater' : 'external'
  }
}

export interface ConfigInput {
  readonly identity: BuildIdentity
  readonly electronVersion: string
  /** The release bucket's public base, or null for a build that publishes no feed. */
  readonly feedBase: string | null
  /** `X.Y.Z` with `+build` already turned into `_build`, or null for the package version. */
  readonly artifactVersion: string | null
  /** A local signing identity is configured; without one the build is unsigned. */
  readonly macSigning: boolean
}

export function builderConfig(input: ConfigInput): Configuration {
  const { identity, feedBase } = input
  const light = identity.variant === 'light'
  const feedChannel = feedChannelOf(identity.channel)
  const mac = feedBase !== null && identity.channel !== null ? darwinFeed(feedChannel, light) : null
  const linux =
    feedBase !== null && identity.channel !== null && !light ? linuxFeed(feedChannel, 'x64') : null
  const store = identity.variant === 'store'
  const versionPattern = input.artifactVersion ?? '${version}'
  return {
    electronVersion: input.electronVersion,
    appId: identity.appId,
    productName: identity.displayName,
    executableName: identity.displayName,
    artifactName: `${store ? 'Store-' : ''}${identity.artifactNamePascal}-${versionPattern}-\${os}-\${arch}.\${ext}`,
    protocols: [{ name: `${identity.displayName} Protocol`, schemes: ['hermes'] }],
    directories: { output: 'release', buildResources: 'packaging' },
    files: [
      'dist/**',
      // node-pty's binding for this target only (scripts/build.ts stages one folder per target).
      '!dist/native/node-pty/prebuilds/**',
      'dist/native/node-pty/prebuilds/${platform}-${arch}/**',
      'package.json',
      'assets/icon.png',
      'assets/icon-mac.png',
    ],
    // Unpacked: the `hermes` CLI reads the renderer there, and node-pty's binding and helpers
    // (dist/native) cannot load or execute from inside the archive.
    asar: { unpack: ['dist/**'] },
    extraResources: [
      { from: 'build/install-stamp.json', to: 'install-stamp.json' },
      { from: 'assets/icon.ico', to: 'icon.ico' },
      // pm's installer, which the first run runs when no Hermes runtime is installed (main/install.ts).
      { from: '../../packaging/install.sh', to: 'install.sh' },
      { from: '../../packaging/install.ps1', to: 'install.ps1' },
      ...(identity.variant === 'bundled' || store
        ? [{ from: 'build/agent-payload', to: 'agent-payload' }]
        : []),
    ],
    // Everything is bundled into dist/; the one native module (node-pty, N-API, so one binary
    // serves every Electron) is staged there per target by scripts/build.ts, not rebuilt here.
    nativeModules: { npmRebuild: false, nodeGypRebuild: false },
    extraMetadata: {
      name: identity.appNamePascal,
      productName: identity.displayName,
      desktopName: identity.appId,
      main: 'dist/main.js',
    },
    publish: null,
    mac: {
      icon: 'assets/icon.icns',
      category: 'public.app-category.developer-tools',
      minimumSystemVersion: '13.0',
      target: [
        { target: 'dmg', arch: ['arm64'] },
        { target: 'zip', arch: ['arm64'] },
      ],
      // Hardened runtime with our entitlements, notarized after signing; unsigned without a certificate.
      sign: input.macSigning
        ? {
            hardenedRuntime: true,
            entitlements: 'packaging/entitlements.mac.plist',
            entitlementsInherit: 'packaging/entitlements.mac.inherit.plist',
          }
        : null,
      notarize: input.macSigning,
      extendInfo: macUsageStrings(identity.displayName),
      publish:
        mac === null
          ? null
          : [{ provider: 'generic', url: `${feedBase}/${mac.directory}/`, channel: mac.channel }],
    },
    dmg: {
      title: 'Hermes Agent Installer',
      icon: 'packaging/dmg-volume.icns',
      background: 'packaging/nous-dmg-2b.tiff',
      iconSize: 96,
      iconTextSize: 11,
      window: { width: 660, height: 400 },
      contents: [
        { x: 253, y: 238, type: 'file' },
        { x: 512, y: 235, type: 'link', path: '/Applications' },
      ],
    },
    win: {
      icon: 'assets/icon.ico',
      executableName: identity.windowsExecutableName,
      legalTrademarks: identity.displayName,
      target: [{ target: 'msix', arch: ['x64', 'arm64'] }],
    },
    msix: {
      identityName: identity.msixIdentityName,
      applicationId: identity.appNamePascal,
      displayName: identity.displayName,
      publisher: identity.msixPublisher,
      publisherDisplayName: identity.msixPublisherDisplayName,
      setBuildNumber: false,
      minVersion: '10.0.22621.0',
      maxVersionTested: '10.0.26100.0',
      capabilities: ['unvirtualizedResources'],
      showNameOnTiles: true,
    },
    linux: {
      icon: 'assets/icon.png',
      category: 'Development',
      maintainer: 'Nous Research <support@nousresearch.com>',
      synopsis: light
        ? 'Remote-only desktop client for Hermes Agent.'
        : 'Native desktop shell for Hermes Agent.',
      target: ['AppImage'],
      publish:
        linux === null
          ? null
          : [
              {
                provider: 'generic',
                url: `${feedBase}/${linux.directory}/`,
                channel: linux.channel,
                useMultipleRangeRequest: false,
              },
            ],
    },
    // electron-builder's default list without the two libraries Electron links that a desktop
    // install happens to have and a minimal Debian or Ubuntu lacks (the binary then fails to load:
    // tests/e2e/deb.test.ts). The t64 packages on Debian 13 and Ubuntu 24.04 provide `libasound2`.
    deb: {
      depends: [
        'libgtk-3-0',
        'libnotify4',
        'libnss3',
        'libxss1',
        'libxtst6',
        'xdg-utils',
        'libatspi2.0-0',
        'libuuid1',
        'libsecret-1-0',
        'libgbm1',
        'libasound2',
      ],
    },
  }
}

function macUsageStrings(name: string): Record<string, string> {
  return {
    CFBundleDisplayName: name,
    CFBundleName: name,
    LSRequiresNativeExecution: 'true',
    NSAudioCaptureUsageDescription: `${name} uses audio capture for voice conversations.`,
    NSCameraUsageDescription: `${name} uses the camera when a plugin or feature you enable requests it.`,
    NSMicrophoneUsageDescription: `${name} uses the microphone for voice input and voice conversations.`,
    NSCalendarsUsageDescription: `${name} needs access to Calendar to provide requested meeting and scheduling support.`,
    NSCalendarsFullAccessUsageDescription: `${name} needs full access to Calendar to read and manage events when explicitly requested.`,
    NSRemindersUsageDescription: `${name} needs access to Reminders to provide requested personal-assistant and scheduling support.`,
    NSRemindersFullAccessUsageDescription: `${name} needs full access to Reminders to read and manage reminders when explicitly requested.`,
    NSScreenCaptureUsageDescription: `${name} captures the screen when you ask the agent to screenshot or record it.`,
    NSLocalNetworkUsageDescription: `${name} connects to devices on your local network when a plugin or feature you enable requests it.`,
    NSAppleMusicUsageDescription: `${name} accesses your music library when a plugin or feature you enable requests it.`,
    NSContactsUsageDescription: `${name} uses Contacts access when you ask it to read or update your address book.`,
    NSAppleEventsUsageDescription: `${name} uses Apple Events to automate apps you explicitly ask it to control.`,
  }
}
