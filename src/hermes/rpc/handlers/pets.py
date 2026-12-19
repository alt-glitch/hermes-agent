"""The same installed Petdex gallery and account-free downloads used by `hermes pets`."""

import base64
from typing import TYPE_CHECKING

import httpx

from hermes.core.config.store import Unreadable
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files, pet_studio
from hermes.rpc.server import Call, Fail, Handlers
from hermes.store import pets
from hermes.tools.media import petdex

if TYPE_CHECKING:
    from hermes.rpc.assembly import Services


def register(handlers: Handlers[Services]) -> None:
    handlers.add(m.PETS_STUDIO)(pet_studio.handle)
    handlers.add(m.PETS_LIST)(listing)
    handlers.add(m.PETS_SELECT)(manage)
    handlers.add(m.PETS_READ)(read)
    handlers.add(m.PETS_THUMB)(thumb)


def listing(call: Call[Services], params: m.PetQuery) -> m.PetGallery:
    try:
        store = pets.Pets(call.services.home.path)
        entries = {row.slug: m.PetEntry(slug=row.slug, name=row.name, installed=True) for row in store.installed()}
        if params.online:
            for item in petdex.gallery(config_files.environ()):
                entries.setdefault(item.slug, m.PetEntry(slug=item.slug, name=item.name, installed=False,
                                                         sheet_url=item.url))
    except (ValueError, OSError, httpx.HTTPError):
        raise Fail("conflict", "Could not load the pet gallery.") from None
    return m.PetGallery(pets=tuple(entries.values()))


def manage(call: Call[Services], params: m.PetSelection) -> m.PetGallery:
    store = pets.Pets(call.services.home.path)
    try:
        match params.action:
            case "remove":
                store.remove(params.slug)
            case "rename":
                store.rename(params.slug, params.name)
            case "install" | "select":
                if params.action == "install":
                    petdex.install(store, params.slug, config_files.environ())
                store.select(params.slug)
    except pets.PetError as error:
        raise Fail("invalid_params", str(error)) from None
    except (ValueError, OSError, Unreadable, httpx.HTTPError):
        raise Fail("conflict", "Could not update this pet. Check its files or retry the download.") from None
    config_files.changed(call.services, "display.pet")
    return listing(call, m.PetQuery())


def read(call: Call[Services], params: m.PetAsset) -> m.PetFile:
    try:
        entry = pets.Pets(call.services.home.path).load(params.slug)
        if not entry:
            raise Fail("not_found", "This pet is not installed.")
        if params.export:
            filename, mime, data = entry.slug + ".zip", "application/zip", entry.archive()
        else:
            filename, data = entry.sheet.name, entry.read_sheet()
            mime = "image/png" if data.startswith(b"\x89PNG") else "image/webp"
    except (OSError, ValueError):
        raise Fail("conflict", "Unable to read the pet sprite.") from None
    return m.PetFile(filename=filename, content_type=mime, data=base64.b64encode(data).decode("ascii"))


def thumb(call: Call[Services], params: m.PetThumbRef) -> m.PetThumb:
    found = petdex.thumbnail(pets.Pets(call.services.home.path), params.slug, params.url, config_files.environ())
    return m.PetThumb(slug=params.slug, data_uri="data:image/png;base64," + base64.b64encode(found).decode()
                      if found else "")
