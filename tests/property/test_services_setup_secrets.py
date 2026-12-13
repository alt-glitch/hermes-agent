"""SECRET-ROUTING and ENV-ROUNDTRIP for setup's key step (`notes/bugclasses/config-auth-providers.md`).

SECRET-ROUTING: whatever a person types at a key prompt (digits only, a mask, quotes, `$`), `config.yaml`
never holds it, and no line setup shows holds it. ENV-ROUNDTRIP: the key reads back from `.env` exactly as
typed (stripped), and a variable already there survives. Driven through the steps (`start`/`answer`) on real
files, for every key-based provider of the menu. `main`'s counterexample: `set_config_value("model.api_key",
"0012345")` wrote `api_key: 12345` into config.yaml; here a key only ever reaches `.env` (`SetKey`).
Broken variant (the key written as `model.api_key` through `SetValue`): `_refs/tmp/services/r2b/broken/`.
"""

import tempfile
from pathlib import Path

from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st
from ruamel.yaml import YAML

from hermes.core.config.store import ConfigStore
from hermes.core.secret import Secret
from hermes.services.setup import start
from hermes.services.setup.model_setup import picker, rows
from hermes.services.setup.steps import Done, Keyed, Masked, Picked, Step, Typed
from hermes.services.setup.wizard import Request

_LISTED = rows("")[0]
_KEYED = [i for i, row in enumerate(_LISTED)
          if not row.members and picker()["providers"].get(row.key, {}).get("flow") in ("api_key", "openrouter")]
KEYS = st.one_of(
    st.from_regex(r"[0-9]{4,12}", fullmatch=True),
    st.just("***"),
    st.text(st.characters(codec="utf-8", exclude_categories=("Cc", "Cs", "Zl", "Zp")), min_size=4, max_size=40)
    .filter(lambda s: s.strip() and s == s.strip()),
)


def _answer(step: Step, key: str) -> Picked | Keyed | Typed:
    match step.ask:
        case Masked():
            return Keyed(Secret(key))
        case _ if step.key == "model.provider":
            return Picked(_ROW[0])
        case _ if step.key in ("model.key.keep", "model.base_url", "model.name"):
            return Typed("")
        case _:
            return Picked(0)


_ROW = [0]


def _strings(node: object) -> set[str]:
    """Every string a parsed YAML document holds, keys and values."""
    if isinstance(node, dict):
        return {s for k, v in node.items() for s in _strings(k) | _strings(v)}
    if isinstance(node, list):
        return {s for item in node for s in _strings(item)}
    return {node} if isinstance(node, str) else set()


@settings(max_examples=60, deadline=None, suppress_health_check=[HealthCheck.too_slow])
@given(row=st.sampled_from(_KEYED), key=KEYS)
@example(row=_KEYED[0], key="0012345")
@example(row=_KEYED[0], key="true")  # in a comment of the config main writes
def test_a_typed_key_reaches_env_only(row: int, key: str) -> None:
    _ROW[0] = row
    with tempfile.TemporaryDirectory() as raw:
        home = Path(raw)
        (home / ".env").write_text("OTHER_SETTING=keep me\n")
        wizard = start(home, {}, Request.MODEL)
        step, said = wizard.now, []
        for _ in range(12):
            if not isinstance(step, Step):
                break
            said.extend(line.text for line in step.said)
            step = wizard.answer(_answer(step, key))
        assert isinstance(step, Done)
        said.extend(line.text for line in step.said)
        config = home / "config.yaml"
        if config.exists():
            # A key written to config.yaml would be a whole value there; the file's comments (main's "true")
            # and numbers are not values the key could hide in.
            assert key not in _strings(YAML(typ="safe").load(config.read_text()))
        if len(key) >= 8:  # shorter ones can occur in any text by chance (a year, a model's version)
            assert not any(key in text for text in said)
            assert not config.exists() or key not in config.read_text()
        env = ConfigStore(home).env()
        assert env.get("OTHER_SETTING") == "keep me"
        provider = picker()["providers"][_LISTED[row].key]
        assert env.get(provider["keys"][0]) == key
