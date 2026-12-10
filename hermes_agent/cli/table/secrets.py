"""`hermes secrets` and its subcommands.

Written once from the original argparse tree by scripts/cli/extract_command_table.py; edited by
hand since. One C(...) per command path: its row in the parent's list, the parser's keywords, the
add_argument calls in order (A), the subparsers action at its position (S), set_defaults data and
the handler (LEGACY unless named).
"""

from hermes_agent.cli.spec import A, C, S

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
    C(('secrets', 'bitwarden', 'setup'),
      help='Interactive wizard: install bws, store access token, pick project',
      arguments=(
        A('--project-id', help='Pre-select a project UUID instead of prompting'),
        A('--access-token', help='Provide the access token non-interactively (will be stored in .env)'),
        A('--server-url', help='Bitwarden region / self-hosted endpoint. Examples: https://vault.bitwarden.com (US, default), https://vault.bitwarden.eu (EU), or your self-hosted URL. Skips the interactive region prompt.'),
    )),
    C(('secrets', 'bitwarden', 'status'),
      help='Show config + binary + token validation status'),
    C(('secrets', 'bitwarden', 'token'),
      help='Rotate the access token: validate a new one and store it in .env',
      arguments=(
        A('--access-token', help='Provide the new token non-interactively (default: masked prompt)'),
        A('--no-verify', action='store_true', help='Store without probing Bitwarden first (not recommended)'),
    )),
    C(('secrets', 'bitwarden', 'sync'),
      help='Fetch secrets now and report what changed',
      arguments=(
        A('--apply', action='store_true', help="Actually export the secrets into the current shell's env (default: dry-run)"),
    )),
    C(('secrets', 'bitwarden', 'disable'),
      help='Turn off the Bitwarden integration'),
    C(('secrets', 'bitwarden', 'install'),
      help='Install the PM-pinned bws binary',
      arguments=(
        A('--force', action='store_true', help='Verify and repair the managed copy'),
    )),
    C(('secrets', 'onepassword'),
      aliases=('op', '1password'),
      help='1Password (op:// references) integration',
      arguments=(
        S(dest='secrets_op_command'),
    )),
    C(('secrets', 'onepassword', 'setup'),
      help='Verify the op CLI, set account / token env var, and enable',
      arguments=(
        A('--account', help='1Password account shorthand or sign-in address (op --account)'),
        A('--token-env', help='Env var holding a service-account token (default OP_SERVICE_ACCOUNT_TOKEN)'),
        A('--token', help='Service-account token to store in .env non-interactively'),
        A('--binary-path', help='Absolute path to the op binary (skips PATH lookup)'),
    )),
    C(('secrets', 'onepassword', 'status'),
      help='Show config + op binary + references'),
    C(('secrets', 'onepassword', 'token'),
      help='Rotate the service-account token: validate and store it in .env',
      arguments=(
        A('--token', help='Provide the new token non-interactively (default: masked prompt)'),
        A('--no-verify', action='store_true', help='Store without probing 1Password first (not recommended)'),
    )),
    C(('secrets', 'onepassword', 'set'),
      help='Map an env var to an op:// reference',
      arguments=(
        A('env_var', help='Environment variable name, e.g. OPENAI_API_KEY'),
        A('reference', help='1Password reference, e.g. op://Private/OpenAI/api key'),
    )),
    C(('secrets', 'onepassword', 'remove'),
      help='Remove an env-var → reference mapping',
      arguments=(
        A('env_var', help='Environment variable name to unmap'),
    )),
    C(('secrets', 'onepassword', 'sync'),
      help='Resolve references now and report what changed',
      arguments=(
        A('--apply', action='store_true', help='Actually export resolved values into the current shell (default: dry-run)'),
    )),
    C(('secrets', 'onepassword', 'disable'),
      help='Turn off the 1Password integration'),
)
