"""Validate session effort against the same model vocabulary the client can see."""

from typing import TYPE_CHECKING

from hermes.model import supported_efforts
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Fail, ParamPath
from hermes.store.catalog import EffortChange

if TYPE_CHECKING:
    from hermes.core.home import Home
    from hermes.rpc.methods import NewSession, UpdateSession
    from hermes.store.catalog import SessionRow


def require(provider: str, model: str, level: str, path: ParamPath) -> None:
    options = supported_efforts(provider, model)
    if level not in options:
        detail = "Choose " + ", ".join(options) + "." if options else "This model takes no effort setting."
        raise Fail("invalid_params", f"Unsupported reasoning effort for {model}. {detail}", path=path)


def validate_create(home: Home, create: NewSession) -> None:
    if create.reasoning is None:
        return
    model = create.model.model if create.model else ""
    provider = create.model.provider if create.model else ""
    if not model or not provider:
        raw = config_files.read(home).merged.get("model")
        section = raw if isinstance(raw, dict) else {"default": raw}
        model = model or str(section.get("default") or "")
        provider = provider or str(section.get("provider") or "")
    require(provider, model, create.reasoning, ParamPath("$.create.reasoning"))


def change(current: SessionRow, update: UpdateSession) -> EffortChange:
    model = (update.model.model if update.model else "") or current.model or ""
    provider = (update.model.provider if update.model else "") or current.provider or ""
    if update.reasoning == "inherit":
        return EffortChange(model, provider, None)
    if not model:
        raise Fail("invalid_params", "Select a model before choosing effort.", path="$.reasoning")
    require(provider, model, update.reasoning or "", ParamPath("$.reasoning"))
    return EffortChange(model, provider, update.reasoning)
