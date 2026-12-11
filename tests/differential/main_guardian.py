"""Ask `main`'s smart-approval reviewer about one command in-process (`approval/smart.py:_smart_approve`).

Run with `main`'s interpreter under `b.sh`: `python main_guardian.py <spec.json>`; the spec names the checkout,
the home (its config routes the `approval` side task), the command and its flag description. Prints one JSON
line: the verdict.
"""
import json
import os
import sys
from pathlib import Path


def main() -> None:
    spec = json.loads(Path(sys.argv[1]).read_text())
    os.environ["HERMES_HOME"] = spec["home"]
    sys.path.insert(0, spec["checkout"])
    from approval.smart import _smart_approve

    print(json.dumps({"verdict": _smart_approve(spec["command"], spec["description"])}))


if __name__ == "__main__":
    main()
