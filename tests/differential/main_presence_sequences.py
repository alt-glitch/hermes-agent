"""Run sequences of presence events through `main`'s own gateway/session_presence.py, in `main`'s environment (b.sh's
python):

    python tests/differential/main_presence_sequences.py < SEQUENCES_JSON > READINGS_JSON

Each sequence is a list of steps `[t, op, params]` on one connection, at monotonic time `t`: `input` (a request
`main`'s gateway touches presence for, on session "s"), `report` (a `client.activity` call's params, applied by
`main`'s `report()`), or `read` (what `active_clients()` reads of the connection: `read_client`). The module's
clock is replaced by the step's time so `report()` computes `now - idle_seconds` as it would live. Prints, per
sequence, each read's `[idle_seconds, can_alert]` (null when nothing was seen).
"""

import json
import sys
import types

from gateway import session_presence


def main() -> None:
    sequences = json.load(sys.stdin)
    now = [0.0]
    session_presence.time = types.SimpleNamespace(monotonic=lambda: now[0])
    out = []
    for steps in sequences:
        transport = types.SimpleNamespace(client_presence=session_presence.ClientPresence())
        reads = []
        for t, op, params in steps:
            now[0] = t
            if op == "input":
                transport.client_presence.seen(None, "s", t)
            elif op == "report":
                assert session_presence.report(transport, params) is None, params
            else:
                reading = transport.client_presence.read_client(t)
                reads.append(None if reading is None else [reading[0], reading[2]])
        out.append(reads)
    json.dump(out, sys.stdout)


if __name__ == "__main__":
    main()
