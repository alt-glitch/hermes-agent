"""Runtime credential selection across fresh conversations, as fixed by main fd29b810cc."""

from contextlib import closing
from pathlib import Path

import pytest
from main_tree import requires_main
from tests.differential.test_model_credentials_vs_main import ENV, home_with_env, run_main

from hermes.model import Caller, ChatRequest, RouteRequest, resolve
from hermes.model.credentials import AuthStore
from hermes.model.types import AssistantTurn, Finish, Route

MAIN = """
import json
from agent.credential_pool import load_pool
picks = []
for i in range(3):
    pool = load_pool("openrouter")
    picked = pool.select(endpoint_url="https://openrouter.ai/api/v1", model="test")
    picks.append(picked.source)
pool = load_pool("openrouter")
print(json.dumps([picks, [[r.source, r.priority, r.request_count] for r in pool.entries()]]))
"""
FIRST, SECOND = (f"env:{key}" for key in ENV)


@requires_main
@pytest.mark.parametrize("strategy", ["fill_first", "least_used", "round_robin"])
def test_each_fresh_runtime_selects_and_records_one_key(tmp_path: Path, strategy: str) -> None:
    home = home_with_env(tmp_path)
    (home / "config.yaml").write_text(f"credential_pool_strategies:\n  openrouter: {strategy}\n")
    expected = run_main(MAIN, home)
    assert expected[0] == [FIRST, FIRST if strategy == "fill_first" else SECOND, FIRST]
    assert sum(row[2] for row in expected[1]) == 3

    (tmp_path / "rewrite").mkdir()
    store = AuthStore.at(tmp_path / "rewrite")
    request = RouteRequest(provider="openrouter", model="test")
    config = {"credential_pool_strategies": {"openrouter": strategy}}
    sent: list[str] = []

    def send(route: Route, *_args: object, **_kwargs: object) -> AssistantTurn:
        sent.append(next(f"env:{name}" for name, value in ENV.items() if value == route.api_key.reveal()))
        return AssistantTurn("ok", (), Finish.STOP)

    for _ in range(3):
        route = resolve(request, ENV, auth=store.read())
        with closing(Caller(route, ENV, store=store, send=send, config=config)) as caller:
            caller.complete(ChatRequest(({"role": "user", "content": "test"},), ()))
    held = store.read().rows("openrouter")
    assert [sent, [[r.source, r.priority, r.request_count] for r in held]] == expected
