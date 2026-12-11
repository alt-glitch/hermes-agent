"""The other side of a generic webhook: services that POST signed events, and a `gh` that records comments.

`post` sends a body to a route the way each provider signs it (`webhooks.mdx`, `main`'s
`gateway/platforms/webhook.py`): GitHub (`X-Hub-Signature-256: sha256=<hex HMAC of the body>`,
`X-GitHub-Event`, `X-GitHub-Delivery`), GitLab (`X-Gitlab-Token`), generic V2 (`X-Webhook-Signature-V2`
over `<timestamp>.<body>` with `X-Webhook-Timestamp`), the rejected body-only V1, Standard Webhooks
(`webhook-id`/`-timestamp`/`-signature: v1,<base64>`), Linear, or none. `fake_gh` writes an executable
that stands in for the GitHub CLI: it appends its arguments as one JSON line to a file and exits 0
(or with the status in `<file>.fail`).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any


def _hex(secret: str, data: bytes) -> str:
    return hmac.new(secret.encode(), data, hashlib.sha256).hexdigest()


def headers_for(scheme: str, secret: str, body: bytes, *, delivery: str, event: str | None = None,
                stamp: int | None = None) -> dict[str, str]:
    now = str(stamp if stamp is not None else int(time.time()))
    found: dict[str, str] = {"Content-Type": "application/json"}
    if scheme == "github":
        found |= {"X-Hub-Signature-256": "sha256=" + _hex(secret, body), "X-GitHub-Delivery": delivery}
        if event:
            found["X-GitHub-Event"] = event
    elif scheme == "gitlab":
        found |= {"X-Gitlab-Token": secret, "X-Request-ID": delivery}
        if event:
            found["X-GitLab-Event"] = event
    elif scheme == "v2":
        found |= {"X-Webhook-Signature-V2": _hex(secret, now.encode() + b"." + body), "X-Webhook-Timestamp": now,
                  "X-Request-ID": delivery}
    elif scheme == "v1":
        found |= {"X-Webhook-Signature": _hex(secret, body), "X-Request-ID": delivery}
    elif scheme == "linear":
        found |= {"Linear-Signature": _hex(secret, body), "X-Request-ID": delivery}
    elif scheme == "standard":
        signed = delivery.encode() + b"." + now.encode() + b"." + body
        mac = base64.b64encode(hmac.new(secret.encode(), signed, hashlib.sha256).digest()).decode()
        found |= {"webhook-id": delivery, "webhook-timestamp": now, "webhook-signature": f"v1,{mac}"}
    else:
        found["X-Request-ID"] = delivery
    return found


def post(port: int, route: str, payload: dict[str, Any], *, scheme: str = "github", secret: str = "s3cret",
         delivery: str | None = None, event: str | None = None, stamp: int | None = None) -> tuple[int, dict[str, Any]]:
    """POST *payload* to `/webhooks/<route>` signed in *scheme*; the status and the JSON answer."""
    body = json.dumps(payload).encode()
    headers = headers_for(scheme, secret, body, delivery=delivery or f"d-{time.monotonic_ns()}", event=event,
                          stamp=stamp)
    request = urllib.request.Request(f"http://127.0.0.1:{port}/webhooks/{route}", data=body, method="POST",
                                     headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        return error.code, json.loads(error.read() or b"{}")
    except (ConnectionError, urllib.error.URLError):
        return 0, {}


def fake_gh(directory: Path) -> tuple[Path, Path]:
    """An executable `gh` stand-in and the file it records each call's arguments in."""
    record = directory / "gh-calls.jsonl"
    script = directory / "gh"
    script.write_text(
        "#!/usr/bin/env python3\nimport json, pathlib, sys\n"
        f"record = pathlib.Path({str(record)!r})\n"
        "with record.open('a') as f:\n    f.write(json.dumps(sys.argv[1:]) + '\\n')\n"
        "fail = record.with_suffix('.fail')\n"
        "if fail.exists():\n    sys.stderr.write('HTTP 422: Validation Failed')\n    sys.exit(int(fail.read_text()))\n")
    script.chmod(0o755)
    return script, record


def gh_calls(record: Path) -> list[list[str]]:
    return [json.loads(line) for line in record.read_text().splitlines()] if record.exists() else []
