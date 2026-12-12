"""One explicit, cancellable image job per profile. Never resubmit on reconnect or restart."""

import base64
import uuid
from dataclasses import replace
from typing import TYPE_CHECKING

from hermes.core import fs, proc, units
from hermes.core.config.store import Unreadable
from hermes.core.owner import Background, Stop
from hermes.model import Cancel, Cancelled
from hermes.rpc import methods as m
from hermes.rpc.handlers import config_files
from hermes.rpc.server import Call, Fail
from hermes.rpc.transport import codec
from hermes.store.pets import Pets
from hermes.tools.media import sprites
from hermes.tools.net import HttpError
from hermes.tools.registry.types import ConversationState, ToolContext

if TYPE_CHECKING:
    from pathlib import Path

    from hermes.core.home import Home
    from hermes.rpc.assembly import Services


def handle(call: Call[Services], params: m.PetTask) -> m.PetStudio:
    services = call.services
    path = services.home.path / ".pet-studio.json"
    try:
        # Two windows can arrive together on separate dispatcher threads.
        with fs.FileLock.beside(path):
            if services.pet_studio is None:
                services.pet_studio = Studio(services.home, path)
            result = services.pet_studio.apply(params)
    except sprites.SpriteError as error:
        raise Fail("invalid_params", str(error)) from None
    except (OSError, ValueError, Unreadable):
        raise Fail("conflict", "Could not read or save the pet studio in this profile.") from None
    if params.action == "adopt":
        config_files.changed(services, "display.pet")
    return result


class Studio:
    def __init__(self, home: Home, path: Path) -> None:
        self.home = home
        self.path = path
        self.worker = home.path / ".pet-worker"
        self.cancel = Cancel()
        self.jobs = Background("pet-studio")

    def close(self) -> None:
        self.cancel.set()
        self.jobs.close(timeout=units.seconds(2))

    def _write(self, state: m.PetStudio) -> m.PetStudio:
        if self.path.is_symlink():
            raise ValueError
        fs.write_json(self.path, codec.encode(state), mode=0o600, indent=None)
        return state

    def _read(self) -> m.PetStudio:
        if self.path.is_symlink() or self.worker.is_symlink():
            raise ValueError
        if not self.path.exists():
            env = config_files.environ(self.home)
            configured = env.get("HERMES_PET_IMAGE_PROVIDER", "").strip().lower()
            if configured not in sprites.PROVIDERS:
                configured = config_files.store(self.home).load(lookup=env.get).get("image_gen.provider")
            return m.PetStudio(provider=configured if configured in sprites.PROVIDERS else "openai")
        if not self.path.is_file() or self.path.stat().st_size > 32 << 20:
            raise ValueError
        return codec.decode(m.PetStudio, fs.read_json(self.path))

    def apply(self, params: m.PetTask) -> m.PetStudio:
        state = self._read()
        if state.stage in ("generating", "hatching") and proc.lease_holder(self.worker) is None:
            state = self._write(replace(state, stage="failed", error="Generation was interrupted."))
        if params.action == "status":
            return state
        if state.token != params.token:
            raise Fail("conflict", "This pet has changed. Refresh before continuing.")
        token = uuid.uuid4().hex
        if state.stage in ("generating", "hatching"):
            if params.action != "cancel":
                raise Fail("conflict", "Pet generation is in progress.")
            result = self._write(replace(state, token=token, stage="cancelled"))
            self.cancel.set()
            return result
        if params.action == "discard":
            return self._write(m.PetStudio(token=token, provider=state.provider))
        if params.action == "adopt" and state.stage == "preview":
            store = Pets(self.home.path)
            pet = store.install(f"companion-{state.token[:12]}", state.name,
                                base64.b64decode(state.atlas, validate=True))
            store.select(pet.slug)
            return self._write(m.PetStudio(token=token, provider=state.provider))
        if params.action == "generate" and state.stage in ("empty", "failed", "cancelled"):
            name, concept = params.name.strip(), params.prompt.strip()
            if (not name or not name.isprintable() or len(name) > 80 or not concept or len(concept) > 1000
                    or not params.style.isprintable() or len(params.style) > 80
                    or params.provider not in sprites.PROVIDERS):
                raise Fail("invalid_params", "Check the pet name, description, style and image provider.")
            ref = sprites.reference(params.reference)
            job = m.PetStudio(token=token, stage="generating", name=name, prompt=concept, style=params.style,
                              provider=params.provider, total=len(sprites.LOOKS))
        elif (params.action in ("hatch", "remix") and state.stage in ("choosing", "cancelled", "failed")
              and 0 <= params.choice < len(state.drafts)):
            ref = state.drafts[params.choice]
            if params.action == "remix":
                job = m.PetStudio(token=token, stage="generating", name=state.name, prompt=state.prompt,
                                  style=state.style, provider=state.provider, total=len(sprites.LOOKS))
            else:
                job = replace(state, token=token, stage="hatching", choice=params.choice,
                              progress=0, total=len(sprites.ACTIONS), error="")
        else:
            raise Fail("conflict", "That step is unavailable. Refresh before continuing.")
        return self._start(job, ref)

    def _start(self, job: m.PetStudio, ref: str) -> m.PetStudio:
        lease = proc.acquire(self.worker)
        if isinstance(lease, proc.Held):
            raise Fail("conflict", "The previous request is still stopping. Try again shortly.")
        self.cancel = Cancel()
        try:
            self._write(job)
            self.jobs.thread(job.stage, self._run, lease, job, ref)
        except BaseException:
            lease.release()
            raise
        return job

    def _publish(self, job: m.PetStudio) -> None:
        # Another client may cancel while this provider is answering. Fence every subsequent call.
        with fs.FileLock.beside(self.path):
            if self._read().token != job.token:
                raise Cancelled
            self._write(job)

    def _run(self, _stop: Stop, lease: proc.Lease, job: m.PetStudio, ref: str) -> None:
        with lease:
            try:
                env = config_files.environ(self.home)
                config = config_files.store(self.home).load(lookup=env.get)
                ctx = ToolContext(home=self.home, cwd=self.home.path, environ=env,
                                  config=sprites.configuration(config, job.provider),
                                  session_id=job.token, platform="desktop", state=ConversationState(),
                                  cancel=self.cancel)
                if job.stage == "generating":
                    for draft in sprites.drafts(ctx, job.prompt, job.style, ref):
                        job = replace(job, drafts=(*job.drafts, draft), progress=job.progress+1)
                        self._publish(job)
                    job = replace(job, stage="choosing")
                else:
                    for atlas in sprites.animate(ctx, ref):
                        job = replace(job, atlas=atlas, progress=job.progress+1)
                        self._publish(job)
                    job = replace(job, stage="preview")
            except Cancelled:
                job = replace(job, stage="cancelled")
            except sprites.SpriteError as error:
                job = replace(job, stage="failed", error=str(error))
            except (HttpError, Unreadable, OSError, ValueError):
                job = replace(job, stage="failed", error="Could not finish generation. Check the image provider.")
            try:
                self._publish(job)
            except (Cancelled, OSError, ValueError):
                # Cancellation changed the token, or storage failed. The next read detects a lost lease.
                return
