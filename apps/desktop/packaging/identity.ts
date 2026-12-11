/**
 * The product identity of a build, from the variant and the release tag: every name-shaped value
 * a build owns (display name, app id, user-data folder, update channel, artifact and MSIX names).
 * The same table `main` ships, so installed apps keep their ids, folders and feeds.
 *
 * Inputs: `HERMES_DESKTOP_VARIANT` ('' | 'light' | 'bundled' | 'store'), `HERMES_PAYLOAD_TAG`
 * (a canary tag `canary.YYYYMMDDTHHMMSSZ-vX.Y.Z` or a commit tag `commit.…`), `HERMES_BUILD_COMMIT`.
 */

const VARIANTS = ['', 'light', 'bundled', 'store'] as const
export type Variant = (typeof VARIANTS)[number]

export interface BuildIdentity {
  readonly variant: Variant
  readonly displayName: string
  readonly appId: string
  readonly appNamePascal: string
  readonly artifactNamePascal: string
  /** The user-data folder: stable builds keep `Hermes`; canary and commit builds get their own. */
  readonly userDataName: string
  readonly channel: string | null
  readonly cliName: string
  readonly windowsExecutableName: string
  readonly msixIdentityName: string
  readonly msixPublisher: string
  readonly msixPublisherDisplayName: string
}

const NAMES = {
  '': { display: 'Hermes', kebab: 'hermes', pascal: 'Hermes' },
  light: { display: 'Hermes Light', kebab: 'hermes-light', pascal: 'HermesLight' },
  bundled: { display: 'Hermes Agent', kebab: 'hermes-bundled', pascal: 'HermesBundled' },
} as const

/** The signing certificate subject Windows matches against an out-of-store package. */
export const OUT_OF_STORE_PUBLISHER = 'CN=Nous Research Inc., O=Nous Research Inc., L=Austin, S=Texas, C=US'
const STORE_PUBLISHER = 'CN=EE6D86E4-606F-4E38-B940-AD7248C9D519'
const CANARY_TAG = /^canary\.20\d{6}T\d{6}Z-v\d+\.\d+\.\d+$/

export function buildIdentity(env: Readonly<Record<string, string | undefined>>): BuildIdentity {
  const named = env['HERMES_DESKTOP_VARIANT'] ?? ''
  const variant = VARIANTS.find(candidate => candidate === named)
  if (variant === undefined) {
    throw new Error(`Unknown HERMES_DESKTOP_VARIANT ${named}: expected '', light, bundled or store`)
  }
  const tag = env['HERMES_PAYLOAD_TAG'] ?? ''
  const commitEnv = env['HERMES_BUILD_COMMIT'] ?? ''
  const commit = /^[a-f0-9]{40}$/.test(commitEnv) ? commitEnv.slice(0, 7) : null
  if (tag.startsWith('commit.') && commit === null)
    throw new Error('A commit build tag requires HERMES_BUILD_COMMIT')
  const store = variant === 'store'
  if (store && commit !== null) throw new Error('Store packaging is only eligible for release tags')
  const canary = CANARY_TAG.test(tag)
  const light = variant === 'light'
  const name = NAMES[store || variant === 'bundled' ? 'bundled' : light ? 'light' : '']
  const kebabSuffix = commit !== null ? `-${commit}` : canary ? '-canary' : ''
  const pascalSuffix = commit !== null ? `Commit${commit}` : canary ? 'Canary' : ''
  const displayName =
    commit !== null ? `${name.display} ${commit}` : canary ? `${name.display} Canary` : name.display
  const cliName = `${light ? 'hermes-light' : 'hermes'}${kebabSuffix}`
  const appNamePascal = `${name.pascal}${pascalSuffix}`
  return {
    variant,
    displayName,
    appId: `com.nousresearch.${name.kebab}${kebabSuffix}`,
    appNamePascal,
    artifactNamePascal: name.pascal,
    userDataName: appNamePascal === name.pascal ? 'Hermes' : appNamePascal,
    channel:
      store || commit !== null
        ? null
        : light
          ? canary
            ? 'light-canary'
            : 'light'
          : canary
            ? 'canary'
            : 'latest',
    cliName,
    windowsExecutableName: kebabSuffix === '' ? displayName : cliName,
    msixIdentityName: store
      ? canary
        ? 'NousResearchInc.HermesAgentCanary'
        : 'NousResearchInc.HermesAgent'
      : `NousResearch.${name.pascal}${pascalSuffix}`,
    msixPublisher: store ? STORE_PUBLISHER : OUT_OF_STORE_PUBLISHER,
    msixPublisherDisplayName: store ? 'Nous Research Inc.' : 'Nous Research',
  }
}
