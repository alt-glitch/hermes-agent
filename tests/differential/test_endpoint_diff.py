"""``ProviderId.parse`` against the alias step of the baseline's credential path,
``hermes_cli/auth.py:resolve_provider`` (``_plugin_aliases().get(s.strip().lower(), ...)``).

Inputs are every name in every old alias table (keys and targets), every provider registry and
overlay id, every bundled provider profile's name and aliases, each as written, upper-cased and
padded with spaces. The new parse gives the old
answer for all of them except these intended differences:

- ``open-router`` is ``openrouter``: the old step passed it through and ``resolve_provider`` then
  raised "unknown provider"; only ``hermes auth`` (``auth_commands._PROVIDER_ALIASES``) mapped it.

The new table also holds no spelling the old tables did not.
"""

from hermes_core.endpoint import ALIASES, ProviderId
from tests.differential.baseline import requires_baseline, run_baseline

INTENDED = {"open-router": "openrouter"}

BASELINE = r"""
import json, sys
import providers as registry
from hermes_cli import auth, auth_commands, models_catalog_static, providers, runtime_provider_custom
from agent import auxiliary_client, image_routing

tables = [auth._PROVIDER_ALIASES, auth._plugin_aliases(), providers.ALIASES, auth_commands._PROVIDER_ALIASES,
          dict(dict.items(models_catalog_static._PROVIDER_ALIASES)),
          dict(models_catalog_static._PROVIDER_ALIASES._plugin_aliases()),
          auxiliary_client._LOCAL_SERVER_ALIASES, dict(registry._ALIASES)]
names = (set(runtime_provider_custom._LLAMACPP_ALIASES) | set(image_routing._NOUS_PROVIDER_ALIASES)
         | set(auth.PROVIDER_REGISTRY) | set(providers.HERMES_OVERLAYS))
for table in tables:
    names.update(table)
    names.update(table.values())
for profile in registry.list_providers():
    names.add(profile.name)
    names.update(profile.aliases)
names = sorted(n for n in names if isinstance(n, str) and n.strip())
aliases = auth._plugin_aliases()
step = lambda s: aliases.get(s.strip().lower(), s.strip().lower())
print(json.dumps({"names": names,
                  "auth": {v: step(v) for n in names for v in (n, n.upper(), f"  {n}  ")}}))
"""


@requires_baseline
def test_provider_names_match_the_credential_path():
    old = run_baseline(BASELINE, None)
    new = {spelling: ProviderId.parse(spelling).name for spelling in old["auth"]}
    differences = {s: (old["auth"][s], new[s]) for s in old["auth"] if old["auth"][s] != new[s]}
    expected = {s: (s.strip().lower(), INTENDED[s.strip().lower()])
                for s in old["auth"] if s.strip().lower() in INTENDED}
    assert differences == expected
    assert set(ALIASES.entries) <= {n.strip().lower() for n in old["names"]}
