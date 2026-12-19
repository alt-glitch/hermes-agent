"""`Session.title` sends the request `main` sent for a session title (the model layer's captured cell
`contracts/intended/fixtures/provider_wire_title.json`, `custom-local`: a custom endpoint), and judges
the reply. A real session against the scripted provider over real HTTP."""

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


def test_a_title_the_model_returned_as_mojibake_is_stored_as_the_user_typed_it(tmp_path: Path) -> None:
    """main d9563b9213, 485b8eecd2: the model's UTF-8 came back through cp1250 ("Ă" and a no-break space for
    "à"), or spelled glyph by glyph in mixed code pages. The title the session gets is the user's text; a reply
    whose damage leaves characters the user never typed is refused, so the derived title stays."""
    whole = "Salutation amicale à Hugo".encode().decode("cp1250")
    spelled = "Arkada" + "ş".encode().decode("cp1252") + "\u0131".encode().decode("cp1253") + "mla buluşma"
    cases = [("Dis bonjour à Hugo de ma part", whole, ("Salutation amicale à Hugo", "llm")),
             ("Arkadaş\u0131mla buluşma plan\u0131", spelled, ("Arkadaş\u0131mla buluşma", "llm")),
             ("Arkadaş\u0131mla", "Arkada" + "ş".encode().decode("cp1252") + "μƒmla", None),   # residue: refused
             ("Plan a trip", "Plan " + "é".encode().decode("cp1252") + " trip",           # nothing typed to restore
              ("Plan " + "é".encode().decode("cp1252") + " trip", "llm"))]
    for n, (opener, reply, expected) in enumerate(cases):
        (tmp_path / str(n)).mkdir()
        with provider(tmp_path / str(n), [], aux_text=json.dumps({"title": reply})) as (home, environ, _log), \
                Session.open(home, environ=environ, cwd=tmp_path) as session:
            assert session.title(opener) == expected, (opener, reply)
