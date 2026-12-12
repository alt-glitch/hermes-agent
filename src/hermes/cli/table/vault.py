"""Commands for the local encrypted browser vault."""

from typing import Annotated, Literal

from hermes.cli.spec import A, Args, C, S


class Add(Args):
    kind: Annotated[Literal["login", "payment", "address"] | None, A('--kind', choices=['login', 'payment', 'address'], help='Item kind (interactive prompt when omitted)')]


class Remove(Args):
    handle: Annotated[str, A('handle', help='Item handle (see `hermes vault list`)')]


class Sources(Args):
    disable: Annotated[str | None, A('--disable', help='Stop using a detected manager: onepassword | bitwarden', metavar='NAME', mutex=1)]
    enable: Annotated[str | None, A('--enable', help='Undo --disable', metavar='NAME', mutex=1)]


class Migrate(Args):
    to: Annotated[Literal["keychain", "file"], A('--to', choices=['keychain', 'file'], required=True, help='Destination for the key')]


NODES = (
    C(('vault',),
      help='Manage the local encrypted autofill vault (add/list/rm credentials)',
      description='Store login credentials in a locally encrypted vault. The agent sees handles and login identifiers (metadata); passwords are injected server-side by browser_vault on the exact origin they were saved for and never enter the conversation.',
      config_free=True, handler='hermes.cli.commands.vault:list_items',
      arguments=(S(dest='vault_action'),)),
    C(('vault', 'add'),
      help='Save a login, card or address ahead of time (optional: the agent asks you on the page when it needs one)',
      handler='hermes.cli.commands.vault:add', arguments=Add),
    C(('vault', 'list'),
      config_free=True, handler='hermes.cli.commands.vault:list_items',
      help='List vault items (metadata only, never values)'),
    C(('vault', 'rm'),
      help='Remove a vault item by handle',
      config_free=True, handler='hermes.cli.commands.vault:remove', arguments=Remove),
    C(('vault', 'sources'),
      help='Show detected password managers (1Password, Bitwarden); they are on automatically',
      groups=(False, ), config_free=('disable', 'enable'),
      handler='hermes.cli.commands.vault:sources', arguments=Sources),
    C(('vault', 'key'),
      help='Show where the local vault key is stored (vault.key file or OS keychain)',
      config_free=True, handler='hermes.cli.commands.vault:key',
      arguments=(S(dest='vault_key_action'),), defaults={'to': None}),
    C(('vault', 'key', 'migrate'),
      help='Move the vault key to the OS keychain or back to vault.key (verified before the old copy is removed)',
      handler='hermes.cli.commands.vault:migrate', arguments=Migrate),
)
