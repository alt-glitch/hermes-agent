"""Run the Live Activity scenarios on `main`'s reporter, in `main`'s environment (b.sh's python):

    python tests/differential/main_mobile_activity.py PLUGIN_DIR OUT_JSON

PLUGIN_DIR is the catalog plugin `main` installs (hermes-official-plugins `hermes-mobile-app-connector`, 2.0.3); its
push/activity.py is imported as the plugin package's module. The reporter's own thread is left out (`_kick` only wakes
it), so the scenario's `flush` steps are the only posts, on the scenario's clock, as `mobile_activity.run` expects.
"""

import importlib.util
import json
import sys
import types
from pathlib import Path


def main() -> None:
    source, out = Path(sys.argv[1]), Path(sys.argv[2])
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from mobile_activity import SCENARIOS, run

    package = types.ModuleType("main_mobile_connector")
    package.__path__ = [str(source)]
    sys.modules["main_mobile_connector"] = package
    push = types.ModuleType("main_mobile_connector.push")
    push.__path__ = [str(source / "push")]
    sys.modules["main_mobile_connector.push"] = push
    name = "main_mobile_connector.push.activity"
    spec = importlib.util.spec_from_file_location(name, source / "push" / "activity.py")
    assert spec is not None and spec.loader is not None
    activity = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = activity
    spec.loader.exec_module(activity)

    def tracker_of(clock, wall, post):
        tracker = activity.Tracker(clock=clock, wall=wall, post=post)
        tracker._kick = lambda: None
        return tracker

    out.write_text(json.dumps({name: run(steps, tracker_of) for name, steps in SCENARIOS.items()}, indent=1))


if __name__ == "__main__":
    main()
