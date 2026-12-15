"""`hermes secrets`: its command paths, in the order its help lists them."""

from typing import Annotated

from hermes.cli.spec import A, Args, C, S, handlers


class OpSet(Args):
    env_var: Annotated[str, A('env_var', help='Environment variable name, e.g. OPENAI_API_KEY')]
    reference: Annotated[str, A('reference', help='1Password reference, e.g. op://Private/OpenAI/api key')]


class OpRemove(Args):
    env_var: Annotated[str, A('env_var', help='Environment variable name to unmap')]


class BwSync(Args):
    apply: Annotated[bool, A('--apply', action='store_true',
                             help="Actually export the secrets into the current shell's env (default: dry-run)")]


class OpSync(Args):
    apply: Annotated[bool, A('--apply', action='store_true',
                             help='Actually export resolved values into the current shell (default: dry-run)')]


class BwToken(Args):
    access_token: Annotated[str | None, A('--access-token',
                                          help='Provide the new token non-interactively (default: masked prompt)')]
    no_verify: Annotated[bool, A('--no-verify', action='store_true',
                                 help='Store without probing Bitwarden first (not recommended)')]


class OpToken(Args):
    token: Annotated[str | None, A('--token', help='Provide the new token non-interactively (default: masked prompt)')]
    no_verify: Annotated[bool, A('--no-verify', action='store_true',
                                 help='Store without probing 1Password first (not recommended)')]


class BwInstall(Args):
    force: Annotated[bool, A('--force', action='store_true', help='Verify and repair the managed copy')]


class BwSetup(Args):
    project_id: Annotated[str | None, A('--project-id', help='Pre-select a project UUID instead of prompting')]
    access_token: Annotated[str | None, A('--access-token',
                                          help='Provide the access token non-interactively (will be stored in .env)')]
    server_url: Annotated[str | None, A('--server-url', help='Bitwarden region / self-hosted endpoint. Examples: https://vault.bitwarden.com (US, default), https://vault.bitwarden.eu (EU), or your self-hosted URL. Skips the interactive region prompt.')]


class OpSetup(Args):
    account: Annotated[str | None, A('--account',
                                     help='1Password account shorthand or sign-in address (op --account)')]
    token_env: Annotated[str | None, A('--token-env',
                                       help='Env var holding a service-account token (default OP_SERVICE_ACCOUNT_TOKEN)')]
    token: Annotated[str | None, A('--token', help='Service-account token to store in .env non-interactively')]
    binary_path: Annotated[str | None, A('--binary-path', help='Absolute path to the op binary (skips PATH lookup)')]


_secrets = handlers('hermes.cli.commands.secrets')

NODES = (
    C(('secrets',),
      help='Manage external secret sources (Bitwarden, 1Password)',
      description='Pull API keys from an external secret manager at process startup instead of storing them in ~/.hermes/.env.  Supports Bitwarden Secrets Manager and 1Password.  See: https://hermes-agent.nousresearch.com/docs/user-guide/secrets/',
      arguments=(
        S(dest='secrets_command'),
    )),
    C(('secrets', 'bitwarden'),
      aliases=('bw',),
      help='Bitwarden Secrets Manager integration',
      arguments=(
        S(dest='secrets_bw_command'),
    )),
    C(('secrets', 'bitwarden', 'setup'), handler=_secrets('bitwarden_setup'),
      help='Interactive wizard: install bws, store access token, pick project',
      arguments=BwSetup),
    C(('secrets', 'bitwarden', 'status'), handler=_secrets('bitwarden_status'),
      help='Show config + binary + token validation status'),
    C(('secrets', 'bitwarden', 'token'), handler=_secrets('bitwarden_token'),
      help='Rotate the access token: validate a new one and store it in .env',
      arguments=BwToken),
    C(('secrets', 'bitwarden', 'sync'), handler=_secrets('bitwarden_sync'),
      help='Fetch secrets now and report what changed',
      arguments=BwSync),
    C(('secrets', 'bitwarden', 'disable'), handler=_secrets('bitwarden_disable'),
      help='Turn off the Bitwarden integration'),
    C(('secrets', 'bitwarden', 'install'), handler=_secrets('bitwarden_install'),
      help='Install the PM-pinned bws binary',
      arguments=BwInstall),
    C(('secrets', 'onepassword'),
      aliases=('op', '1password'),
      help='1Password (op:// references) integration',
      arguments=(
        S(dest='secrets_op_command'),
    )),
    C(('secrets', 'onepassword', 'setup'), handler=_secrets('onepassword_setup'),
      help='Verify the op CLI, set account / token env var, and enable',
      arguments=OpSetup),
    C(('secrets', 'onepassword', 'status'), handler=_secrets('onepassword_status'),
      help='Show config + op binary + references'),
    C(('secrets', 'onepassword', 'token'), handler=_secrets('onepassword_token'),
      help='Rotate the service-account token: validate and store it in .env',
      arguments=OpToken),
    C(('secrets', 'onepassword', 'set'), handler=_secrets('onepassword_set'),
      help='Map an env var to an op:// reference',
      arguments=OpSet),
    C(('secrets', 'onepassword', 'remove'), handler=_secrets('onepassword_remove'),
      help='Remove an env-var → reference mapping',
      arguments=OpRemove),
    C(('secrets', 'onepassword', 'sync'), handler=_secrets('onepassword_sync'),
      help='Resolve references now and report what changed',
      arguments=OpSync),
    C(('secrets', 'onepassword', 'disable'), handler=_secrets('onepassword_disable'),
      help='Turn off the 1Password integration'),
)
