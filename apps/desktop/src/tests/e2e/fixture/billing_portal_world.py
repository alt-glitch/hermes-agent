"""A local Nous Portal for the desktop's billing E2E (the integration suite's stand-in with Remote Spending
enforced: a keep-going change needs billing:manage, and opening the device page approves the step-up). Signs the
home given as the first argument in to it, prints {"portal": url}, and stops when stdin closes."""

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[6]
sys.path.insert(0, str(REPO))

from tests.integration.nous_portal_standin import PortalStandIn, signed_in  # noqa: E402


def main() -> None:
    portal = PortalStandIn()
    portal.remote_spending = True
    try:
        (Path(sys.argv[1]) / "auth.json").write_text(json.dumps(signed_in(portal.url)))
        print(json.dumps({"portal": portal.url}), flush=True)
        sys.stdin.read()
    finally:
        portal.close()


if __name__ == "__main__":
    main()
