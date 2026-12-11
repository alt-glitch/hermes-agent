"""`Session.title` sends the request `main` sent for a session title (the model layer's captured cell
`contracts/intended/fixtures/provider_wire_title.json`, `custom-local`: a custom endpoint), and judges
the reply. A real session against the scripted provider over real HTTP."""
from __future__ import annotations

import json
from pathlib import Path

from tests.integration.test_agent_session import provider

from hermes.agent import Session

CELL = json.loads((Path(__file__).resolve().parents[2] / "contracts" / "intended" / "fixtures"
                   / "provider_wire_title.json").read_text())["custom-local"]


def test_the_title_request_is_mains(tmp_path: Path) -> None:
    opener = CELL["request"]["body"]["messages"][-1]["content"]
    with provider(tmp_path, [], aux_text='{"title": "Rotate Postgres logs on Ubuntu"}') as (home, environ, log):
        config = (home.path / "config.yaml").read_text().replace("fake-model", CELL["model"])
        (home.path / "config.yaml").write_text(config)
        with Session.open(home, environ=environ, cwd=tmp_path) as session:
            titled = session.title(opener)
        sent = [json.loads(line) for line in log.read_text().splitlines() if line]
    body = next(r["body"] for r in sent if r["path"].endswith("/chat/completions"))
    assert body == CELL["request"]["body"]
    assert titled == ("Rotate Postgres logs on Ubuntu", "llm")
