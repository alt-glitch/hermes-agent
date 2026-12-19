"""Properties of ``hermes.core.redact``.

REDACT-LEAK: a vendor token in any wrapper (JSON, repr, header, URL query, env assignment, CLI flag,
ANSI wrap or split, backslash escape, control-char split, percent-encoding, glued to a word) leaves no
8-character window of its body in the output, read raw or decoded, under every source.
REDACT-CORRUPTION: benign text (code, prose, paths, near-miss slugs) comes back unchanged, and text
holding a secret changes only inside the secret's span.
REDACT-ALGEBRA: redaction is idempotent; a stream fed in any chunking gives ``redact`` of the whole;
cost is linear on adversarial repetitions (t(4n) / t(n) < 6).
TS11: ``cap`` cuts only redacted text, and a secret at any offset around the head or tail cut leaves
no 8-character common substring with the output.
"""

import json
import re
import string
import time
from collections.abc import Callable
from urllib.parse import unquote

import pytest
from hypothesis import HealthCheck, example, given, settings
from hypothesis import strategies as st

from hermes.core.redact import Mode, Redacted, Redactor, Source, cap, cdp_url

ALNUM = string.ascii_letters + string.digits
B64URL = ALNUM + "_-"
# (literal prefix, body alphabet, body length): one grammar per vendor family.
VENDORS = [("sk-proj-", ALNUM, 40), ("sk-ant-api03-", ALNUM, 60), ("sk-", ALNUM, 48), ("ghp_", ALNUM, 36),
           ("github_pat_", ALNUM, 40), ("gho_", ALNUM, 36), ("xoxb-", ALNUM, 30), ("AIza", ALNUM, 35),
           ("GOCSPX-", ALNUM, 28), ("hf_", ALNUM, 34), ("AKIA", string.ascii_uppercase + string.digits, 16),
           ("xai-", ALNUM, 40), ("gsk_", ALNUM, 40), ("sk_live_", ALNUM, 24), ("glpat-", ALNUM, 20),
           ("npm_", ALNUM, 36), ("pypi-", ALNUM, 40), ("tvly-", ALNUM, 32), ("pplx-", ALNUM, 40), ("r8_", ALNUM, 37),
           ("fw_", ALNUM, 32), ("dop_v1_", ALNUM, 40), ("eyJ", B64URL, 30), ("bot123456789:AA", B64URL, 33)]


def make_secret(prefix: str, alphabet: str, body: str) -> str:
    """A body led by mixed character classes never reads as a word slug (``sk-learn-extra``)."""
    seed = "QZ79" if alphabet[0] == "A" and "a" not in alphabet else "Qz7x"
    return prefix + (seed + body)[:max(len(body), 16)]


Pick = Callable[[int, int], int]


def _split(s: str, pick: Pick, noise: str) -> str:
    i = pick(6, len(s) - 1)
    return s[:i] + noise + s[i:]


def _pct(s: str, pick: Pick) -> str:
    return "".join(f"%{ord(c):02X}" if pick(0, 2) == 0 else c for c in s)


# Each wrapper puts the secret in a context some leak path produces.
WRAPPERS: dict[str, Callable[[str, Pick], str]] = {
    "bare": lambda s, p: f"token {s} here",
    "json_field": lambda s, p: f'{{"api_key": "{s}"}}',
    "json_prose": lambda s, p: f'{{"msg": "use {s} now"}}',
    "json_escaped": lambda s, p: f'"{{\\"msg\\": \\"key {s}\\"}}"',
    "repr": lambda s, p: repr({"key": s}),
    "repr_list": lambda s, p: repr([s, "x"]),
    "auth_header": lambda s, p: f"Authorization: Bearer {s}",
    "api_header": lambda s, p: f"curl -H 'x-api-key: {s}' https://api.example.com",
    "url_query": lambda s, p: f"GET https://api.example.com/v1?key={s}&page=2",
    "url_query_pct_quotes": lambda s, p: f"https://api.example.com/v1?q=%22{s}%22",
    "env": lambda s, p: f"OPENAI_API_KEY={s}",
    "export_quoted": lambda s, p: f"export SERVICE_TOKEN='{s}'",
    "cli_flag": lambda s, p: f"tool --api-key {s} run",
    "cli_eq": lambda s, p: f"tool --token={s}",
    "ansi_wrap": lambda s, p: f"out \x1b[32m{s}\x1b[0m done",
    "ansi_split": lambda s, p: "out " + _split(s, p, "\x1b[0m") + " done",
    "ctrl_split": lambda s, p: "out " + _split(s, p, "\x00\x08\u200b\x7f\x1b"[p(0, 4)]) + " end",
    "backslash_quotes": lambda s, p: f'"value": "\\"{s}\\""',
    "escaped_newlines": lambda s, p: f"line1\\n{s}\\nline3",
    "percent_encoded": lambda s, p: "q=" + _pct(s, p),
    "glue_dash": lambda s, p: f"backup-{s}",
    "glue_paren": lambda s, p: f"({s}),",
    "glue_period": lambda s, p: f"key is {s}.",
    "yaml": lambda s, p: f"  api_key: {s}",
    "multiline": lambda s, p: f"first line\nsecond {s}\nthird line",
}
# Benign text each rule has been tempted by: none of it may change.
BENIGN = [
    "The quick brown fox jumps over the lazy dog.", "fn(api_key=api_key, token=token)",
    "auth=basic", "commit 770108ef16a2b3c4d5e6f708192a3b4c5d6e7f80",
    "max_tokens = 4096", "MAX_TOKENS=4096", "def get_token_count(tokens): return len(tokens)", "author=Jane Doe",
    "The secretary passed the key to the keynote speaker.", "npm install @types/node", "time 12:34:56 and ratio 3:4",
    "C:\\Users\\dev\\AppData", "if password == confirm_password:", "x = {'key': value}", "--token-file /path/to/file",
    "Task skill_ghp_handler done", "passkey support added", "auth_header = build_auth(request)", "keyboard=us",
    "tokens_used: 1234", "GITHUB_TOKEN=${{ secrets.GITHUB_TOKEN }}", "export OPENAI_API_KEY=$OPENAI_API_KEY",
    "api_key: ${OPENROUTER_API_KEY}", "Bearer token expired", "for key in sorted(d): print(key)", "token=None",
    "password=", "key=1", "pass=true", "2026-12-10T10:20:30.123456+00:00", "uuid 3e4a1c2b-5d6f-4a7b-8c9d-0e1f2a3b4c5d",
    "scikit-learn==1.5.0", "see https://docs.python.org/3/library/secrets.html", "the sk-hynix fab",
    "use the --password-stdin flag", "Set API_KEY in your .env file", "the token budget is 2000",
    "Traceback (most recent call last):", '  File "app.py", line 3, in <module>', "ValueError: bad input",
    "status=200 bytes=5120", "SELECT * FROM users WHERE id = 3;", "ls -la /var/log", "git push origin main",
    "image: ghcr.io/org/app:1.2.3", "background-color: #ff0000;", "1. Install\n2. Configure\n3. Run",
    "| a | b |\n|---|---|\n| 1 | 2 |", "def f(x):\n    return x * 2", '{"name": "hermes", "version": 3}',
    "-----BEGIN PUBLIC KEY-----", "the bearer of bad news", "Send the `Authorization: Bearer` header.",
]
SOURCES = [Mode(), Mode(source=Source.CODE), Mode(source=Source.TERMINAL), Mode(source=Source.CODE_OUTPUT),
           Mode(sentinel=True, source=Source.CODE), Mode(force=True, urls=True, egress=True)]
R = Redactor()

vendor = st.sampled_from(VENDORS)


@st.composite
def secrets(draw) -> tuple[str, str]:
    """``(token, body)``: a vendor token with an opaque body; ``body`` is what must not survive."""
    prefix, alphabet, n = draw(vendor)
    token = make_secret(prefix, alphabet, draw(st.text(alphabet, min_size=n, max_size=n)))
    return token, token[len(prefix):]


def picker(data) -> Pick:
    return lambda lo, hi: data.draw(st.integers(lo, hi))


_NOISE = re.compile(r"\x1b\[[0-9;]*[A-Za-z]|[\x00-\x08\x0b-\x1f\x7f\u200b-\u200f\u2060\ufeff]")


def readings(out: str) -> list[str]:
    """The output as a reader could take it: raw, noise stripped, percent- and backslash-decoded."""
    plain = _NOISE.sub("", out)
    return [out, plain, unquote(plain), re.sub(r"\\+(.)", r"\1", unquote(plain))]


def windows(body: str, size: int = 8) -> set[str]:
    return {body[i:i + size] for i in range(len(body) - size + 1)}


def survivors(out: str, body: str) -> set[str]:
    return {w for form in readings(out) for w in windows(body) if w in form}


# --- REDACT-LEAK ---------------------------------------------------------------------------------

@settings(max_examples=1500, suppress_health_check=[HealthCheck.too_slow])
@given(secrets(), st.sampled_from(sorted(WRAPPERS)), st.sampled_from(SOURCES), st.data())
@example(("ghp_aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gH3jK5", "aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gH3jK5"),
         "url_query_pct_quotes", Mode(), None)
def test_no_window_of_a_secret_body_survives(secret, wrapper, mode, data):
    token, body = secret
    pick = picker(data) if data is not None else (lambda lo, hi: lo)
    text = WRAPPERS[wrapper](token, pick)
    out = R.redact(text, mode)
    assert not survivors(out, body), (text, out)


# --- REDACT-CORRUPTION ---------------------------------------------------------------------------

word = st.from_regex(r"[a-z]{1,10}|[0-9]{1,3}", fullmatch=True)
_ENV_LINE = re.compile(r"(?:export[ \t]+)?[A-Z][A-Z0-9_]*=")


def _ends_line(part: str) -> bool:
    """An assignment snippet ends its line: in script output a ``NAME=`` line's value is the rest of
    the line (``env`` prints ``DB_PASSWORD=first second`` raw), and ``password=`` takes what follows."""
    return bool(_ENV_LINE.match(part)) or part.endswith(("=", ":"))


def _join(parts: list[str], seps: list[str]) -> str:
    return "".join(p + ("\n" if _ends_line(p) and "\n" not in s else s) for p, s in zip(parts, seps)).strip()


benign = st.lists(st.sampled_from(BENIGN) | word, min_size=1, max_size=8).flatmap(
    lambda parts: st.lists(st.sampled_from([" ", "\n", "  ", "\n\n"]), min_size=len(parts), max_size=len(parts)).map(
        lambda seps: _join(parts, seps)))


@settings(max_examples=1500)
@given(benign, st.sampled_from(SOURCES))
@example("fn(api_key=api_key, token=token)", Mode())
@example("auth=basic", Mode())
def test_benign_text_is_unchanged(text, mode):
    assert R.redact(text, mode) == text


@pytest.mark.parametrize("text, token", [("pip install sk-learn-extra", "sk-learn-extra"),
                                         ("cd /srv/sk-prod-deployment-01/logs", "sk-prod-deployment-01"),
                                         ("sk-learn-demo", "sk-learn-demo"),
                                         ("token sk-ant-stored here", "sk-ant-stored")])
def test_a_free_standing_vendor_token_is_masked_even_when_it_reads_as_words(text: str, token: str) -> None:
    """`main` masks these (only its URL guard excuses word slugs); the differential corpus found the one
    `main` hides and this tree showed (`test_core_redact_vs_main.py`)."""
    assert token not in R.redact(text, Mode())


# (before, after) around the secret: the wrapper's own text must survive too.
FRAMES = [("token ", " here"), ("OPENAI_API_KEY=", ""), ('{"api_key": "', '"}'), ("Authorization: Bearer ", ""),
          ("tool --api-key ", " run"), ("(", "),"), ("key is ", "."), ("out \x1b[32m", "\x1b[0m done")]


@settings(max_examples=1000)
@given(benign, secrets(), st.sampled_from(FRAMES), benign, st.sampled_from(["\n", " \n", "\n\n"]))
def test_a_secret_changes_only_its_own_span(left, secret, frame, right, sep):
    before, after = left + sep + frame[0], frame[1] + sep + right
    out = R.redact(before + secret[0] + after)
    assert out.startswith(before) and out.endswith(after), out
    assert len(out) - len(before) - len(after) > 0  # the secret's span holds a mask


# --- REDACT-ALGEBRA ------------------------------------------------------------------------------

@st.composite
def mixed(draw) -> str:
    """Benign text, wrapped secrets, PEM blocks and arbitrary characters, interleaved."""
    pick = picker(draw(st.data()))
    parts = []
    for kind in draw(st.lists(st.sampled_from(["benign", "secret", "pem", "noise"]), min_size=1, max_size=6)):
        if kind == "benign":
            parts.append(draw(benign))
        elif kind == "secret":
            parts.append(WRAPPERS[draw(st.sampled_from(sorted(WRAPPERS)))](draw(secrets())[0], pick))
        elif kind == "pem":
            parts.append("-----BEGIN RSA PRIVATE KEY-----\nMIIEowIBAAKCAQEAx" + draw(st.text(B64URL, min_size=20, max_size=40))
                         + "\n" + "Zm9vYmFyYmF6cXV4MTIzNDU2Nzg5MA" * draw(st.integers(0, 2)) + "\n-----END RSA PRIVATE KEY-----")
        else:
            parts.append(draw(st.text(st.sampled_from(list("=:'\"\\ \n\t%&?@/-_.;,{}[]()x1Z\x1b")), max_size=30)))
    return draw(st.sampled_from(["\n", " ", ""])).join(parts)


@settings(max_examples=1500, suppress_health_check=[HealthCheck.too_slow])
@given(mixed(), st.sampled_from(SOURCES + [Mode(source=Source.SECRET_FILE)]))
@example("Authorization: Bearer abcdef...2345", Mode())
@example('{"api_key": "abcDEF...L789"}', Mode())
# A credential store's value keeps its last 4 characters, here ``one;``; read again, the assignment rule took the value
# without the trailing ``;`` and masked ``Noneou...one`` once more (a shuffled run, 2026-12-15).
@example("token=Noneout sk-proj-Qz7x000000000000000000000000000000000000 done;", Mode(source=Source.SECRET_FILE))
def test_redaction_is_idempotent(text, mode):
    once = R.redact(text, mode)
    assert R.redact(once, mode) == once, (text, once)


@settings(max_examples=1500, suppress_health_check=[HealthCheck.too_slow])
@given(mixed(), st.sampled_from([Mode(), Mode(source=Source.TERMINAL), Mode(source=Source.CODE), Mode(sentinel=True)]),
       st.data())
@example("x\nghp_aB3dE5gH7jK9mN1pQ3sT5vX7zA9cE1gH3jK5 y\n", Mode(), None)
def test_stream_in_any_chunking_equals_whole(text, mode, data):
    cuts = sorted(data.draw(st.lists(st.integers(0, len(text)), max_size=8))) if data is not None else [5, 9, 30]
    stream = R.stream(mode)
    pieces = [text[a:b] for a, b in zip([0, *cuts], [*cuts, len(text)])]
    assert "".join(stream.feed(p) for p in pieces) + stream.flush() == R.redact(text, mode), pieces


UNITS = {
    "backslash": "\\", "eq": "a=", "key_eq": "key=", "quote": '"', "sk_dot": "sk-a.", "colon": "a:",
    "pw_space": "password ", "bearer": "Bearer ", "url_query": "?token=a&", "at": "a@", "flag": "--token ",
    "semicolon": "password=a;", "brace": "${", "json": '{"api_key":', "esc": "\x1b[", "pct": "%a", "ctrl": "ab\x01",
    "tab_key": "key\t", "user_pass": "u:p ", "digits": "1", "b64": "Ab+/", "apos": "'a", "dash_word": "-a ",
    "connstr": "Password=", "netrc": "machine a login b password ", "num_key": '"token": 1', "backslash_colon": "\\\\:",
    "pem": "-----BEGIN RSA PRIVATE KEY-----\n", "b64_line": "QUJDREVGR0hJSktMTU5PUFFSU1RVVldY\n", "sk_nl": "sk-abc\n",
    "ghp_escape": "ghp_\\n", "auth": "Authorization: ", "cookie": "Cookie: a=b; ", "dsn": "postgres://u:p@h/ ",
    "phone": "+1234567 ", "jwt": "eyJabcdefghijkl.", "telegram": "123456789:", "kv": "Password=a;Server=b;",
}


def _cost(text: str) -> float:
    best = float("inf")
    for _ in range(5):  # the best of five: a shared machine's load only ever adds time
        start = time.perf_counter()
        for mode in (Mode(force=True, urls=True, egress=True), Mode(force=True, source=Source.SECRET_FILE)):
            R.redact(text, mode)
        best = min(best, time.perf_counter() - start)
    return best


@pytest.mark.parametrize("unit", sorted(UNITS))
def test_cost_is_linear_on_repetitions(unit):
    small, large = (UNITS[unit] * (n // len(UNITS[unit])) for n in (16_000, 64_000))
    ratio = _cost(large) / max(_cost(small), 1e-4)
    assert ratio < 6, (unit, ratio)


# --- TS11 ----------------------------------------------------------------------------------------

def longest_common_substring(a: str, b: str) -> int:
    best, prev = 0, [0] * (len(b) + 1)
    for ca in a:
        cur = [0] * (len(b) + 1)
        for j, cb in enumerate(b, 1):
            if ca == cb:
                cur[j] = prev[j - 1] + 1
                best = max(best, cur[j])
        prev = cur
    return best


@settings(max_examples=40, deadline=None)
@given(secrets(), st.sampled_from(["head", "tail"]))
def test_a_secret_across_a_cap_cut_leaves_no_fragment(secret, side):
    token, body = secret  # a mask may keep the vendor label (``bot123456789:``), never the body
    limit, filler = 400, "lorem ipsum dolor sit amet " * 40
    cut = int(limit * 0.4) if side == "head" else len(filler) - (limit - int(limit * 0.4))
    for offset in range(cut - len(token) - 2, cut + 3):
        # The token stands as its own word: a token glued inside a word is not one (REDACT-CORRUPTION).
        out = cap(R.redact(f"{filler[:offset]} {token} {filler[offset:]}"), limit)
        assert longest_common_substring(out, body) < 8, (offset, out)


def test_cap_takes_only_redacted_text():
    with pytest.raises(TypeError):
        cap("raw output " * 100, 50)  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        Redacted("not redacted")
    assert isinstance(cap(R.redact("x" * 100), 50), Redacted)


# --- REDACT-NUMERIC-CREDENTIAL (main 5a75ee30e4): YAML loads `api_key: 918273645546372819` as an int ---

NUMERIC_SECRET_KEYS = ["api_key", "password", "client_secret", "DB_PASSWORD", "access_token", "secret"]
PLAIN_NUMBER_KEYS = ["max_tokens", "port", "ratio", "token_count", "timeout"]


@given(st.sampled_from(NUMERIC_SECRET_KEYS), st.one_of(st.integers(10**5, 10**19), st.floats(1000.25, 1e9)),
       st.sampled_from(PLAIN_NUMBER_KEYS), st.integers(1, 65535), st.booleans())
@example("api_key", 918273645546372819, "port", 8080, False)
@example("client_secret", 3.14159e5, "max_tokens", 4096, True)  # a corrupting sibling forces the hard pass
@settings(max_examples=80, deadline=None)
def test_a_credential_typed_as_a_number_is_masked_and_other_numbers_keep_their_type(key, secret, other, number,
                                                                                    sibling):
    """Structured payloads (`walk`) and their JSON and repr text (`redact`): the number under a
    credential key is gone, a number under any other key comes back as the same number."""
    payload = {key: secret, "provider": {key: secret}, other: number, "flag": True}
    if sibling:
        payload["cmd"] = "psql; export DB_PASSWORD=pw1longervalue99"
    walked = Redactor().walk(payload)
    assert "_redaction" not in walked  # masked in place, not the whole payload withheld
    assert str(secret) not in repr(walked)
    assert (walked[other], walked["flag"]) == (number, True) and type(walked[other]) is int
    fields = {key: secret, other: number}
    for text in (json.dumps(fields), json.dumps({"output": json.dumps(fields)}), str(fields)):
        out = Redactor().redact(text, Mode(force=True))
        assert str(secret) not in out, out
        assert re.search(rf"{other}\\*[\"']: {number}\b", out), out


# --- a CDP endpoint's token (main a62cb1a61e) ---------------------------------------------------

CDP_TOKEN = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P6q7R8s9T0u1V2w3X4y5Z6a7B8c9D0e1F2"
CDP_TARGET = "0a1b2c3d-4e5f-4789-abcd-ef0123456789"


@pytest.mark.parametrize("text", [
    f"https://cdp.example.com/{CDP_TOKEN}/json/version",
    f"Cannot connect to host https://cdp.example.com/{CDP_TOKEN} ssl",
    f"(https://cdp.example.com/{CDP_TOKEN}).", f"HTTPS://CDP.EXAMPLE.COM/{CDP_TOKEN}",
    f"https://cdp.example.com/{CDP_TOKEN}?session=1", f"https://cdp.example.com//{CDP_TOKEN}",
    f"HTTPSConnectionPool(host='cdp.example.com', port=443): Max retries exceeded with url: /{CDP_TOKEN}/json/version",
])
def test_a_token_in_a_cdp_url_path_is_masked_and_the_host_kept(text):
    """Hosted CDP gateways carry their token as a path segment, and urllib3 repeats the path
    without the host: neither may print it. The host and Chrome's own target id stay readable."""
    out = cdp_url(text)
    assert CDP_TOKEN not in out and "***" in out
    assert "cdp.example.com" in out.lower() or "url: /***/json/version" in out
    target = f"wss://cdp.example.com/{CDP_TOKEN}/devtools/browser/{CDP_TARGET}"
    assert cdp_url(target) == f"wss://cdp.example.com/***/devtools/browser/{CDP_TARGET}"
    assert cdp_url("wss://u:pw-secret@h.example/x?token=abc&other=1") == "wss://u:***@h.example/x?token=***&other=1"
    assert cdp_url(None) == ""


@pytest.mark.parametrize("spacing", ["", " ", "  "])
def test_named_vendor_token_has_no_visible_head_or_tail(spacing: str) -> None:
    """Credentials in a named field leave no fragment. Preserve all text outside the value."""
    raw = "sk-proj-abcdefghijklmnopqrstuvwx1234"
    text = '{"api_key":' + spacing + '"' + raw + '"}'
    assert Redactor().redact(text, Mode(force=True)) == text.replace(raw, "***")
