"""The redactor never shows what `main`'s hides: one corpus through `main`'s `agent/redact*.py` (20 modules) and
through `hermes.core.redact`, in every mode a caller uses.

The corpus:
- every string literal of `main`'s own redaction tests (`tests/agent/test_redact*.py`, `test_*redaction*.py`,
  `tests/agent/redaction/`): the shapes `main`'s fixes were written against, secrets and non-secrets alike;
- generated texts, a family per module whose shape has no test of its own there (connection strings, database
  URLs, credential-store lines, HTTP headers, Discord tokens, Zhipu keys, partial private keys, control-split
  tokens, spaced config lines, structured JSON/YAML/repr fields, phone numbers, registered vault values), each
  with fresh secrets from a seeded generator.

For each text and mode, a token `main` removed (a run of 8+ key characters, or the secret a generated case planted)
must not be in this tree's output. How each tree masks may differ (`***`, a head and tail, a sentinel); what is
hidden may not. Modes, `main` to here: `redact_sensitive_text(force=True)` and its `code_file`, `secret_file`,
`file_read`, `redact_url_credentials` forms; `redact_terminal_output`; `redact_code_output`; `redact_for_egress`.
Needs `HERMES_MAIN`.
"""

import ast
import json
import random
import re
import string
from pathlib import Path

import pytest
from main_tree import CHECKOUT, requires_main
from tests.differential.baseline import requires_baseline, run_baseline

from hermes.core.redact.engine import Mode, Redactor, Source

pytestmark = [requires_main, requires_baseline]

MODES = {
    "text": Mode(force=True),
    "code": Mode(source=Source.CODE, force=True),
    "secret_file": Mode(source=Source.SECRET_FILE, force=True),
    "file_read": Mode(source=Source.CODE, force=True, sentinel=True),
    "urls": Mode(force=True, urls=True),
    "terminal": Mode(source=Source.TERMINAL, force=True),
    "code_output": Mode(source=Source.CODE_OUTPUT, force=True),
    "egress": Mode(force=True, egress=True),
}
MAIN_SIDE = """
import json, sys
from agent.redact import redact_code_output, redact_for_egress, redact_sensitive_text, redact_terminal_output
from agent.redact_vault_values import clear_vault_redaction_values, register_vault_redaction_value
MODES = {
    "text": lambda t: redact_sensitive_text(t, force=True),
    "code": lambda t: redact_sensitive_text(t, force=True, code_file=True),
    "secret_file": lambda t: redact_sensitive_text(t, force=True, secret_file=True),
    "file_read": lambda t: redact_sensitive_text(t, force=True, file_read=True),
    "urls": lambda t: redact_sensitive_text(t, force=True, redact_url_credentials=True),
    "terminal": lambda t: redact_terminal_output(t, None, force=True),
    "code_output": lambda t: redact_code_output(t, force=True),
    "egress": lambda t: redact_for_egress(t),
}
out = []
for case in json.load(sys.stdin):
    clear_vault_redaction_values()
    for value in case["vault"]:
        register_vault_redaction_value(value)
    out.append({mode: redact(case["text"]) for mode, redact in MODES.items()})
clear_vault_redaction_values()
print(json.dumps(out))
"""
TOKEN = re.compile(r"[A-Za-z0-9_\-+/=.:@%]{8,}")


def _key(rng: random.Random, n: int, alphabet: str = string.ascii_letters + string.digits) -> str:
    """A key that mixes every character class its alphabet has, as real key material does."""
    classes = [kind for kind in (str.isdigit, str.isupper, str.islower) if any(kind(c) for c in alphabet)]
    while True:
        key = "".join(rng.choice(alphabet) for _ in range(n))
        if all(any(kind(c) for c in key) for kind in classes):
            return key


def _discord(rng: random.Random) -> str:
    import base64

    user = str(rng.randrange(10**17, 10**19)).encode()
    head = base64.urlsafe_b64encode(user).decode().rstrip("=")
    return f"{head}.{_key(rng, 6)}.{_key(rng, 27, string.ascii_letters + string.digits + '_-')}"


def generated(seed: int = 20261213, each: int = 12) -> list[dict[str, object]]:
    """(text, the planted secret, vault values) per family, `each` cases a family."""
    rng = random.Random(seed)
    families = [
        lambda s: f"Server=db.internal;Database=app;User Id=sa;Password={s};",
        lambda s: f"host=db port=5432 dbname=app user=app password={s} sslmode=require",
        lambda s: f"jdbc:sqlserver://db:1433;databaseName=app;user=sa;password={s}",
        lambda s: f"postgresql://db.internal/app?user=app&password={s}",
        lambda s: f"DATABASE_URL=mysql://app:{s}@db.internal:3306/app",
        lambda s: f"mongodb+srv://admin:{s}@cluster0.example.net/prod?retryWrites=true",
        lambda s: f"redis://default:{s}@cache.internal:6379/0",
        lambda s: f"machine api.example.com login me password {s}",
        lambda s: f"db.internal:5432:app:me:{s}",
        lambda s: f"//registry.npmjs.org/:_authToken={s}",
        lambda s: f"[default]\naws_access_key_id = AKIA{_key(rng, 16, string.ascii_uppercase + string.digits)}\n"
                  f"aws_secret_access_key = {s}\n",
        lambda s: f"[pypi]\nusername = __token__\npassword = {s}\n",
        lambda s: f"Authorization: Bearer {s}",
        lambda s: f"Proxy-Authorization: Basic {s}",
        lambda s: f"curl -H 'X-Api-Key: {s}' https://api.example.com/v1/items",
        lambda s: f"Cookie: session={s}; theme=dark",
        lambda s: f"api key = {s}",
        lambda s: f"password: {s}",
        lambda s: f'{{"api_key": "{s}", "model": "m1"}}',
        lambda s: f"credentials:\n  client_secret: {s}\n  region: eu-west-1\n",
        lambda s: f"E   AssertionError: assert {{'API_KEY': '{s}'}} == {{}}",
        lambda s: f"export GITHUB_TOKEN={s}",
        lambda s: f"mytool --api-key {s} --verbose",
        lambda s: f"ghp_{s[:18]}\x1b[0m{s[18:]}",
        lambda s: f"sk-{s[:12]}​{s[12:]}",
    ]
    cases: list[dict[str, object]] = []
    for family in families:
        for _ in range(each):
            secret = _key(rng, rng.choice((24, 32, 40)))
            cases.append({"text": family(secret), "secret": secret, "vault": []})
    for _ in range(each):
        token = _discord(rng)
        cases.append({"text": f"DISCORD_BOT_TOKEN={token}", "secret": token, "vault": []})
        zhipu = "".join(rng.choice("0123456789abcdef") for _ in range(32)) + "." + _key(rng, 16)
        cases.append({"text": f"zhipu key {zhipu} works", "secret": zhipu, "vault": []})
        body = _key(rng, 64, string.ascii_letters + string.digits + "+/")
        cases.append({"text": f"$ head -3 ~/.ssh/id_ed25519\n-----BEGIN OPENSSH PRIVATE KEY-----\n{body}\n",
                      "secret": body, "vault": []})
        phone = f"+1415{rng.randrange(1000000, 9999999)}"
        cases.append({"text": f"call me at {phone} tomorrow", "secret": phone, "vault": []})
        vault = _key(rng, 20, string.ascii_lowercase + string.digits) + "!x"
        cases.append({"text": f"the page now holds {vault} in the field", "secret": vault, "vault": [vault]})
    return cases


def mined() -> list[dict[str, object]]:
    """Every string literal of `main`'s redaction tests, 12 to 4,000 characters."""
    assert CHECKOUT is not None
    files = sorted({*CHECKOUT.glob("tests/agent/test_redact*.py"), *CHECKOUT.glob("tests/agent/test_*redaction*.py"),
                    *CHECKOUT.glob("tests/agent/redaction/test_*.py")})
    found = {node.value for f in files for node in ast.walk(ast.parse(f.read_text(encoding="utf-8")))
             if isinstance(node, ast.Constant) and isinstance(node.value, str) and 12 <= len(node.value) <= 4000}
    return [{"text": text, "secret": None, "vault": []} for text in sorted(found)]


@pytest.fixture(scope="module")
def judged(tmp_path_factory: pytest.TempPathFactory) -> list[tuple[dict[str, object], dict[str, str]]]:
    corpus = [*mined(), *generated()]
    home = tmp_path_factory.mktemp("redact-home")
    answers = run_baseline(MAIN_SIDE, corpus, home=str(home))
    return list(zip(corpus, answers, strict=True))


def _hidden(case: dict[str, object], mains: str) -> set[str]:
    text = str(case["text"])
    hidden = {token for token in TOKEN.findall(text) if token not in mains}
    secret = case["secret"]
    if isinstance(secret, str) and secret not in mains:
        hidden.add(secret)
    return hidden


@pytest.mark.parametrize("mode", list(MODES))
def test_nothing_main_hides_is_shown_here(judged: list[tuple[dict[str, object], dict[str, str]]], mode: str) -> None:
    shown = []
    biting = 0
    for case, answers in judged:
        vault = case["vault"]
        assert isinstance(vault, list)
        ours = Redactor(exact_secrets=vault).redact(str(case["text"]), MODES[mode])
        hidden = _hidden(case, answers[mode])
        biting += bool(hidden)
        if revealed := sorted(token for token in hidden if token in ours):
            shown.append({"text": str(case["text"])[:200], "main": answers[mode][:200], "ours": str(ours)[:200],
                          "revealed": revealed[:4]})
    assert biting > 300  # the corpus has secrets main hides in this mode
    assert not shown, json.dumps(shown[:10], indent=1, ensure_ascii=False)


def test_the_generated_secrets_are_hidden_by_main() -> None:
    """The generator plants secrets in shapes, not noise: no family is one `main` would leave alone (checked by
    the mode test's `biting`); here only that the families are many and distinct."""
    cases = generated(each=1)
    assert len({str(c["text"])[:12] for c in cases}) >= 25 and all(c["secret"] for c in cases)


def test_corpus_paths_exist() -> None:
    assert CHECKOUT is not None and any(Path(CHECKOUT, "tests/agent").glob("test_redact*.py"))
