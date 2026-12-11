"""A stand-in for the Raft CLI's `raft --profile P agent bridge --wake-adapter wake-channel
--wake-channel-endpoint URL`, run by the gateway in place of the real `raft` (the test puts a wrapper
named `raft` first on the profile's PATH).

It records how it was started (argv, `RAFT_PROFILE`, `RAFT_CHANNEL_TOKEN`, and which other variables
reached it) in `$RAFT_STANDIN_DIR/bridge.json` and then stays up, as the real bridge does, until it is
stopped. The test plays the bridge's side of the wake channel itself: `POST <endpoint>` with
`X-Raft-Bridge-Token`, as `main`'s adapter documented it.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

if __name__ == "__main__":
    folder = Path(os.environ.get("RAFT_STANDIN_DIR") or Path(sys.argv[0]).parent)
    record = {"argv": sys.argv[1:], "pid": os.getpid(), "profile": os.environ.get("RAFT_PROFILE"),
              "token": os.environ.get("RAFT_CHANNEL_TOKEN"), "env": sorted(os.environ)}
    (folder / "bridge.json.tmp").write_text(json.dumps(record))
    (folder / "bridge.json.tmp").rename(folder / "bridge.json")
    while True:
        time.sleep(1)
