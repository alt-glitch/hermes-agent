"""The active profile's login sources: its local encrypted store (metadata and write-only fields) and the
password managers beside it (main tui_gateway/methods_vault.py over agent/vault_backends); and whether the
user's own signed-in browser profile can be used on this machine (the Settings row beside the vault)."""

from dataclasses import asdict
from typing import TYPE_CHECKING

from hermes.core.config.views import VaultSection
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.tools.browser.vault.sources import Login, Sessions
    from hermes.tools.browser.vault.store import Item


def _package():
    """The vault package, loaded by the first vault call: the server's start does not pay for its crypto."""
    from hermes.tools.browser.vault import keys, sources, store

    return keys, sources, store


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.VAULT_LIST)(items)
    handlers.add(m.VAULT_ADD)(save)
    handlers.add(m.VAULT_UPDATE)(save)
    handlers.add(m.VAULT_REMOVE)(remove)
    handlers.add(m.VAULT_SOURCES)(sources)
    handlers.add(m.VAULT_SOURCE_SET)(switch)
    handlers.add(m.VAULT_UNLOCK)(unlock)
    handlers.add(m.VAULT_LOCK)(lock)
    handlers.add(m.BROWSER_REAL_PROFILE)(real_profile)


def real_profile(call: Call[Services], params: m.Empty) -> m.RealProfileSupport:
    """Checked before the user turns the setting on, as main's status did, so the row can say why it cannot."""
    from hermes.tools.browser.real_profile import blocker

    why = blocker(config_files.environ(call.services.home))
    return m.RealProfileSupport(available=why is None, blocker=why)


def _metadata(item: Item) -> m.VaultItem:
    login = item.identifier
    return m.VaultItem(id=item.id, kind=item.kind, label=item.label, origin=item.origin,
                       identifier_type=login.kind if login else None, identifier=login.value if login else None,
                       has_otp=item.has_otp, created_at=item.created_at)


def _login(login: Login, backend: str) -> m.VaultItem:
    return m.VaultItem(id=login.id, kind="login", label=login.label, origin=login.origin,
                       identifier_type="username" if login.identifier else None, identifier=login.identifier,
                       has_otp=False, created_at=login.created_at, backend=backend)


def _settings(call: Call[Services]) -> VaultSection:
    home = call.services.home
    return config_files.store(home).load(lookup=config_files.environ(home).get).view(VaultSection)


def _sessions(services: Services) -> Sessions:
    _, sources, _ = _package()
    with services.vault_sessions_lock:
        if services.vault_sessions is None:
            services.vault_sessions = sources.Sessions()
        return services.vault_sessions


def _vault(call: Call[Services]):
    _, _, store = _package()
    home = call.services.home
    if (home.path / "vault").is_symlink():
        raise Fail("conflict", "Cannot use a linked vault directory.")
    vault = store.VaultStore(home.path, storage=_settings(call).key_storage)
    if vault.path.is_symlink() or vault.key_path.is_symlink():
        raise Fail("conflict", "Cannot use linked vault files.")
    return vault


def items(call: Call[Services], params: m.Empty) -> m.VaultItems:
    """The local items, then every enabled, unlocked manager's logins; a locked manager adds nothing."""
    keys, managers, _ = _package()
    try:
        local = [_metadata(item) for item in _vault(call).items()]
    except (keys.VaultError, OSError, ValueError):
        raise Fail("conflict", "Could not unlock the vault. Check the key and try again.") from None
    settings, environ = _settings(call), config_files.environ(call.services.home)
    managed: list[m.VaultItem] = []
    for manager, present, off in managers.detected(settings, environ):
        if not present or off:
            continue
        try:
            logins = managers.source(manager, settings, environ, environ, _sessions(call.services)).logins()
        except (managers.SourceError, ValueError) as error:
            raise Fail("conflict", str(error)) from None
        managed.extend(_login(login, manager.value) for login in logins)
    return m.VaultItems(items=(*local, *managed))


def sources(call: Call[Services], params: m.Empty) -> m.VaultSources:
    """The local vault first, then each password manager whether installed or not."""
    _, managers, _ = _package()
    settings, environ = _settings(call), config_files.environ(call.services.home)
    rows = [m.VaultSource(name="local", display_name="Hermes vault", enabled=True, needs_unlock=False,
                          unlocked=True, installed=True)]
    for manager, present, off in managers.detected(settings, environ):
        on = present and not off
        unlocked = on and managers.source(manager, settings, environ, environ, _sessions(call.services)).unlocked()
        rows.append(m.VaultSource(name=manager.value, display_name=manager.display_name, enabled=on,
                                  needs_unlock=True, unlocked=unlocked, installed=present))
    return m.VaultSources(sources=tuple(rows))


def switch(call: Call[Services], params: m.VaultSourceSwitch) -> m.VaultSourceSwitch:
    """On removes the opt-out (detected managers are on by default); off writes it, then locks the manager.
    The write goes first: a refused write (busy, unreadable) leaves the manager on and still unlocked, as
    main refuses an ignored write before it locks."""
    _, managers, _ = _package()
    if params.name not in managers.Manager:
        raise Fail("invalid_params", f"unknown vault source: {params.name}")
    manager, path = managers.Manager(params.name), ("vault", params.name, "enabled")
    if params.enabled:
        config_files.write(call.services.home, lambda doc: doc.delete(path))
    else:
        config_files.write(call.services.home, lambda doc: doc.set(path, False))
        _sessions(call.services).lock(manager)
    config_files.changed(call.services, "vault")
    return m.VaultSourceSwitch(name=params.name, enabled=params.enabled)


def unlock(call: Call[Services], params: m.VaultUnlock) -> m.VaultUnlocked:
    _, managers, _ = _package()
    settings, environ = _settings(call), config_files.environ(call.services.home)
    enabled = {manager for manager, present, off in managers.detected(settings, environ) if present and not off}
    if params.name not in managers.Manager or managers.Manager(params.name) not in enabled:
        raise Fail("invalid_params", f"{params.name} is not an enabled password manager")
    if not params.password:
        raise Fail("invalid_params", "master password is required")
    source = managers.source(managers.Manager(params.name), settings, environ, environ, _sessions(call.services))
    try:
        source.unlock(params.password)
    except managers.SourceError as error:
        raise Fail("conflict", str(error).replace(params.password, "[REDACTED]")) from None
    return m.VaultUnlocked(name=params.name, unlocked=True)


def lock(call: Call[Services], params: m.VaultLock) -> m.Ok:
    _, managers, _ = _package()
    if params.name is not None and params.name not in managers.Manager:
        raise Fail("invalid_params", f"unknown vault source: {params.name}")
    _sessions(call.services).lock(None if params.name is None else managers.Manager(params.name))
    return m.Ok()


def save(call: Call[Services], params: m.AddVaultItem | m.UpdateVaultItem) -> m.VaultItem:
    keys, _, _ = _package()
    changes = {} if params.secret is None else {k: v for k, v in asdict(params.secret).items() if v is not None}
    try:
        vault = _vault(call)
        if isinstance(params, m.AddVaultItem):
            return _metadata(vault.add(params.category, params.label, changes, params.origin))
        updated = vault.update(params.id, label=params.label, origin=params.origin, secret=changes)
        if updated is None:
            raise Fail("not_found", "This vault item no longer exists.")
        return _metadata(updated)
    except (keys.VaultError, OSError, ValueError):
        raise Fail("conflict", "Could not save the item. Check the origin, required fields and vault key.") from None


def remove(call: Call[Services], params: m.VaultRef) -> m.Ok:
    keys, _, _ = _package()
    try:
        if not _vault(call).remove(params.id):
            raise Fail("not_found", "This vault item no longer exists.")
        return m.Ok()
    except (keys.VaultError, OSError, ValueError):
        raise Fail("conflict", "Could not remove the vault item.") from None
