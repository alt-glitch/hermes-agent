"""ROUTE-SWITCH-STALE: after `hermes model` picks provider P and model M, the `model` section is P's route and
nothing of the previous one: no inline key or key pointer (`api_key`, `api`, `key_env`, `api_key_env`), P's own
base URL and API mode, and a `context_length` pin only when it was set for this same provider and model. The
rest of the file (other sections, comments) is untouched, and the turn's resolver sends M to P's endpoint.

Driven through the setup writer (`hermes.services.setup._files.Files`, the one place `hermes model` writes the
route) on real files, from generated starting sections, over sequences of picks. `main` kept `context_length`
across a switch (baseline counterexample in `notes/bugclasses/config-auth-providers.md`).
"""

from __future__ import annotations

import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.config.store import read_tree
from hermes.core.endpoint import Endpoint
from hermes.model import resolve, turn_request
from hermes.services.setup._files import Files
from hermes.services.setup._model import picker
from hermes.services.setup.changes import SetRoute
from hermes.services.setup.steps import model_id, provider_id

_PICKABLE = sorted(
    slug
    for slug, p in picker()["providers"].items()
    if p.get("flow") in ("api_key", "openrouter") and p.get("base_url") and p.get("keys")
)
STALE = st.fixed_dictionaries(
    {},
    optional={
        "api_key": st.just("sk-old-inline"),
        "api": st.just("x"),
        "key_env": st.just("OLD_KEY"),
        "api_key_env": st.just("OLD_KEY"),
        "api_mode": st.sampled_from(["anthropic_messages", "codex_responses"]),
        "base_url": st.just("http://localhost:8080/v1"),
        "context_length": st.just(32768),
        "provider": st.sampled_from(["custom", *_PICKABLE]),
        "default": st.just("old/model"),
    },
)
PICK = st.tuples(st.sampled_from(_PICKABLE), st.sampled_from(["m-1", "m-2"]))


def _pick(files: Files, slug: str, model: str) -> None:
    provider = picker()["providers"][slug]
    files.apply(SetRoute(provider_id(slug), model_id(model), provider["base_url"], provider.get("api_mode")))


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(start=STALE, picks=st.lists(PICK, min_size=1, max_size=4))
@example(
    start={
        "provider": "custom",
        "base_url": "http://localhost:8080/v1",
        "api_mode": "anthropic_messages",
        "context_length": 32768,
        "key_env": "LOCAL_KEY",
        "default": "old/model",
    },
    picks=[("openrouter", "m-1")],
)
def test_a_pick_leaves_only_the_new_route(start: dict[str, object], picks: list[tuple[str, str]]) -> None:
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw)
        lines = "".join(f"  {key}: {value}\n" for key, value in start.items())
        (home / "config.yaml").write_text(f"model:\n{lines}# my note\nterminal:\n  backend: local\n")
        files = Files(home)
        previous = (start.get("provider"), start.get("default"))
        pinned = "context_length" in start
        for slug, model in picks:
            _pick(files, slug, model)
            section = read_tree(home / "config.yaml")["model"]
            provider = picker()["providers"][slug]
            assert not {"api_key", "api", "key_env", "api_key_env"} & section.keys(), section
            assert section["provider"] == slug and section["default"] == model
            assert section.get("base_url") == provider["base_url"]
            assert section.get("api_mode") == provider.get("api_mode"), section
            pinned = pinned and previous == (slug, model)
            assert ("context_length" in section) == pinned, (previous, section)
            previous = (slug, model)
            route = resolve(turn_request(read_tree(home / "config.yaml")), {provider["keys"][0]: "sk-test"})
            assert route.model == model and route.endpoint == Endpoint.parse(provider["base_url"]), route
        assert "# my note" in (home / "config.yaml").read_text()
        assert read_tree(home / "config.yaml")["terminal"] == {"backend": "local"}
