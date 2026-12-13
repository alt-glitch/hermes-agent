"""The active profile's local encrypted store, exposed as metadata and write-only fields."""

from dataclasses import asdict
from typing import TYPE_CHECKING

from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail, Handlers

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services
    from hermes.tools.browser.vault.store import Item


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.VAULT_LIST)(items)
    handlers.add(m.VAULT_ADD)(save)
    handlers.add(m.VAULT_UPDATE)(save)
    handlers.add(m.VAULT_REMOVE)(remove)


def _metadata(item: Item) -> m.VaultItem:
    login = item.identifier
    return m.VaultItem(id=item.id, kind=item.kind, label=item.label, origin=item.origin,
                       identifier_type=login.kind if login else None, identifier=login.value if login else None,
                       has_otp=item.has_otp, created_at=item.created_at)


def _vault(call: Call[Services]):
    from hermes.core.config.views import VaultSection
    from hermes.tools.browser.vault.store import VaultStore

    home = call.services.home
    if (home.path / "vault").is_symlink():
        raise Fail("conflict", "Cannot use a linked vault directory.")
    options = config_files.store(home).load(lookup=config_files.environ(home).get).view(VaultSection)
    store = VaultStore(home.path, storage=options.key_storage)
    if store.path.is_symlink() or store.key_path.is_symlink():
        raise Fail("conflict", "Cannot use linked vault files.")
    return store


def items(call: Call[Services], params: m.Empty) -> m.VaultItems:
    from hermes.tools.browser.vault.keys import VaultError

    try:
        return m.VaultItems(items=tuple(_metadata(item) for item in _vault(call).items()))
    except (VaultError, OSError, ValueError):
        raise Fail("conflict", "Could not unlock the vault. Check the key and try again.") from None


def save(call: Call[Services], params: m.AddVaultItem | m.UpdateVaultItem) -> m.VaultItem:
    from hermes.tools.browser.vault.keys import VaultError

    changes = {} if params.secret is None else {k: v for k, v in asdict(params.secret).items() if v is not None}
    try:
        store = _vault(call)
        if isinstance(params, m.AddVaultItem):
            return _metadata(store.add(params.category, params.label, changes, params.origin))
        updated = store.update(params.id, label=params.label, origin=params.origin, secret=changes)
        if updated is None:
            raise Fail("not_found", "This vault item no longer exists.")
        return _metadata(updated)
    except (VaultError, OSError, ValueError):
        raise Fail("conflict", "Could not save the item. Check the origin, required fields and vault key.") from None


def remove(call: Call[Services], params: m.VaultRef) -> m.Ok:
    from hermes.tools.browser.vault.keys import VaultError

    try:
        if not _vault(call).remove(params.id):
            raise Fail("not_found", "This vault item no longer exists.")
        return m.Ok()
    except (VaultError, OSError, ValueError):
        raise Fail("conflict", "Could not remove the vault item.") from None
