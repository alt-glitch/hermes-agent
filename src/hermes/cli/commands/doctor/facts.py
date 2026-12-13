"""What every doctor check reads, gathered once and frozen: the home, the environment a turn sees,
config.yaml as written and as effective, `auth.json`, the route a turn resolves, and the model
package's read-only inventory (which providers hold a usable credential or sign-in).

Reading never writes: no store is opened for writing, no lock is taken, no directory is made
(READ-SURFACE-DIVERGENCE). A home whose config.yaml cannot be read stops the run with `NotBuilt`
before anything prints: main reports its own YAML parser's messages there.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any

from hermes.cli.context import NotBuilt

if TYPE_CHECKING:
    from hermes.cli.commands.status import TurnView
    from hermes.cli.context import Context
    from hermes.core.home import Home
    from hermes.model import AuthSnapshot, Inventory, Route


@dataclass(frozen=True, slots=True)
class Facts:
    home: Home
    path: Path                      # the home directory
    shown: str                      # the home as main shows it (`~/...` under the account home)
    account: Path                   # the account home (`~`)
    environ: Mapping[str, str]      # the launch environment
    env: Mapping[str, str]          # the launch environment with the home's `.env` applied
    dotenv: Mapping[str, str]       # `.env` as written
    dotenv_exists: bool
    written: Mapping[str, Any]      # config.yaml as written, `{}` when there is none
    config: Mapping[str, Any]       # the effective config
    config_exists: bool
    view: TurnView
    auth: AuthSnapshot
    managed_dir: Path | None        # the administrator's managed scope (`/etc/hermes`), when present
    inventory: Inventory            # per provider: is its credential or sign-in usable (read-only)
    fix: bool = False               # `--fix`: a check that can repair what it finds does
    context: Context[object] | None = None

    @property
    def fixes_config(self) -> bool:
        """`--fix` may write config.yaml: not under `--ignore-user-config`/`--safe-mode` (nothing may change it)."""
        return self.fix and not (self.context is not None and self.context.ignores_user_config)

    def reread(self) -> Facts:
        """config.yaml and `.env` read again, after a `--fix` repair changed them. Only the files: the route and
        logins a turn sees stay as gathered, so a repair can never turn into a refusal halfway through."""
        from hermes.cli.commands.config.read import load

        assert self.context is not None
        profile = load(self.context)
        return replace(self, env=profile.env, dotenv=profile.dotenv, dotenv_exists=(self.path / ".env").exists(),
                       written=profile.written, config=profile.config,
                       config_exists=(self.path / "config.yaml").exists())

    def section(self, *path: str) -> Mapping[str, Any]:
        """The effective config's mapping at *path*, `{}` when absent or not a mapping."""
        node: Any = self.config
        for key in path:
            node = node.get(key) if isinstance(node, Mapping) else None
        return node if isinstance(node, Mapping) else {}

    def env_value(self, name: str) -> str:
        return str(self.env.get(name) or self.dotenv.get(name) or "").strip()


def gather(ctx: Context[object], *, fix: bool = False) -> Facts:
    from hermes.cli.commands.config.read import load
    from hermes.cli.commands.status import turn_view
    from hermes.core.config.store import ConfigStore, Unreadable
    from hermes.model import AuthStore, inventory

    home = ctx.home
    try:
        ConfigStore(home.path).user()
    except Unreadable:
        raise NotBuilt("hermes doctor (with an unreadable config.yaml)") from None
    try:
        view = turn_view(home, ctx.environ)
    except NotBuilt as refused:
        raise NotBuilt(refused.what.replace("hermes status", "hermes doctor")) from None
    profile = load(ctx)
    account = Path(_account(ctx.environ))
    return Facts(home, home.path, shown(home.path, account), account, ctx.environ, profile.env, profile.dotenv,
                 (home.path / ".env").exists(), profile.written, profile.config,
                 (home.path / "config.yaml").exists(), view, AuthStore.at(home.path).read(), profile.managed_dir,
                 inventory(home.path, profile.config, profile.env), fix, ctx)


def _account(environ: Mapping[str, str]) -> str:
    from hermes.core import paths

    return paths.user_home(environ) or os.path.expanduser("~")


def shown(path: Path, account: Path) -> str:
    """main's `display_hermes_home`: `~/<rest>` under the account home, else the path itself."""
    try:
        return "~/" + path.relative_to(account).as_posix()
    except ValueError:
        return str(path)


def credential_route(f: Facts, *, without_base_url: bool = False) -> Route | None:
    """The route a turn resolves, for the questions that do not depend on the model id: when only
    `model.default` is missing, the same request with a stand-in model (provider and key do not
    depend on it). None when no provider resolves at all, a provider this build does not serve
    included (`unserved` names it). *without_base_url*: the provider `auto` picks with
    `model.base_url` set aside (a remote URL under `auto` is not trusted to mean a custom endpoint)."""
    from hermes.model import RouteError, RouteRequest, resolve

    if f.view.route is not None and not without_base_url:
        return f.view.route
    section: Any = f.config.get("model")
    section = dict(section) if isinstance(section, dict) else {"default": section}
    if without_base_url:
        section.pop("base_url", None)
    try:
        request = RouteRequest.from_section(section, dict(f.section("agent")), model="model", config=f.config)
        return resolve(request, f.env, auth=f.auth)
    except RouteError:
        return None
    except ValueError:
        raise NotBuilt("hermes doctor (with a model section the resolver refuses)") from None


def unserved(f: Facts) -> str:
    """The provider a turn names that this build has no row for (main served it, often through a
    plugin), as the user wrote it; `""` when the turn's provider is served or none is named."""
    from hermes.model import RouteProblem

    failure = f.view.failure
    if failure is None or failure.problem is not RouteProblem.UNSUPPORTED:
        return ""
    return str(f.section("model").get("provider") or "").strip() or "auto"
