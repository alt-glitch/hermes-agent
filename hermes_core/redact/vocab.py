"""What counts as a credential: vendor token grammars, secret-bearing names, and the value gates.

Pure predicates over strings. Regexes compile on first use through ``rx``.
"""

from __future__ import annotations

import functools
import re

rx = functools.cache(re.compile)

# Every pattern opens on a literal prefix of 2+ characters: the prefix gates the scan and labels the
# non-reusable mask. Some ``sk-`` keys carry dotted body segments; a unit is one body char after an
# optional dot, so a body never spans ``..`` and never swallows sentence punctuation.
VENDOR_PATTERNS: tuple[str, ...] = (
    r"sk-[A-Za-z0-9_-](?:\.?[A-Za-z0-9_-]){9,}",
    r"ctx7sk-[A-Za-z0-9_-]{10,}",                   # Context7
    r"ghp_[A-Za-z0-9]{10,}", r"github_pat_[A-Za-z0-9_]{10,}", r"gho_[A-Za-z0-9]{10,}",
    r"ghu_[A-Za-z0-9]{10,}", r"ghs_[A-Za-z0-9]{10,}", r"ghr_[A-Za-z0-9]{10,}",  # GitHub
    r"xapp-\d+-[A-Za-z0-9-]{10,}", r"xox[baprs]-[A-Za-z0-9-]{10,}",  # Slack
    r"AIza[A-Za-z0-9_-]{30,}", r"GOCSPX-[A-Za-z0-9_-]{8,}",  # Google API key, OAuth client secret
    r"ya29\.(?:[a-z]\.)?[A-Za-z0-9_-]{20,}", r"AQ\.[A-Za-z0-9_-]{40,}", r"1//0[A-Za-z0-9_-]{20,}",
    r"pplx-[A-Za-z0-9]{10,}", r"fal_[A-Za-z0-9_-]{10,}", r"fc-[A-Za-z0-9]{10,}",
    r"bb_live_[A-Za-z0-9_-]{10,}", r"gAAAA[A-Za-z0-9_=-]{20,}", r"AKIA[A-Z0-9]{16}",
    r"sk_live_[A-Za-z0-9]{10,}", r"sk_test_[A-Za-z0-9]{10,}", r"rk_live_[A-Za-z0-9]{10,}",  # Stripe
    # SendGrid: key id + secret, or a bare key id that does not read as a snake_case name or a call.
    r"SG\.(?:[A-Za-z0-9_-]{22,}\.[A-Za-z0-9_-]{10,}|(?![a-z0-9_]{22,}(?![A-Za-z0-9_-]))"
    r"(?![A-Z0-9_]{22,}(?![A-Za-z0-9_-]))[A-Za-z0-9_-]{22,}(?!\())",
    r"hf_[A-Za-z0-9]{10,}", r"r8_[A-Za-z0-9]{10,}", r"npm_[A-Za-z0-9]{10,}", r"pypi-[A-Za-z0-9_-]{10,}",
    r"dop_v1_[A-Za-z0-9]{10,}", r"doo_v1_[A-Za-z0-9]{10,}",
    r"am_(?:org_)?[A-Za-z0-9]{20,}",                 # AgentMail: no separator in the body
    r"sk_[A-Za-z0-9_]{10,}",                          # ElevenLabs
    r"tvly-(?:[A-Za-z0-9]{1,8}-){0,3}[A-Za-z0-9]{10,}",
    r"exa_[A-Za-z0-9]{10,}", r"gsk_[A-Za-z0-9]{10,}", r"syt_[A-Za-z0-9]{10,}", r"retaindb_[A-Za-z0-9]{10,}",
    r"hsk-[A-Za-z0-9]{10,}", r"mem0_[A-Za-z0-9]{10,}", r"brv_[A-Za-z0-9]{10,}", r"xai-[A-Za-z0-9]{30,}",
    r"ntn_[A-Za-z0-9]{10,}", r"fw-[A-Za-z0-9]{30,}", r"fw_[A-Za-z0-9]{30,}", r"fpk_[A-Za-z0-9]{30,}",
    r"glpat-[A-Za-z0-9_\-]{10,}", r"gloas-[A-Za-z0-9_\-]{10,}", r"gldt-[A-Za-z0-9_\-]{10,}",  # GitLab
    r"glrt-[A-Za-z0-9_.\-]{10,}", r"glrtr-[A-Za-z0-9_.\-]{10,}", r"glcbt-[A-Za-z0-9_\-]{10,}",
    r"glptt-[A-Za-z0-9_\-]{10,}", r"glft-[A-Za-z0-9_\-]{10,}", r"glimt-[A-Za-z0-9_\-]{10,}",
    r"glagent-[A-Za-z0-9_\-]{10,}", r"glsoat-[A-Za-z0-9_\-]{10,}", r"glffct-[A-Za-z0-9_\-]{10,}",
    r"glwt-[A-Za-z0-9_\-]{10,}", r"GR1348941[A-Za-z0-9_\-]{10,}",
    r"glsa_[A-Za-z0-9]{10,}(?:_[A-Fa-f0-9]{8})?", r"glc_eyJ[A-Za-z0-9+/]{29,}={0,3}",  # Grafana
    r"pk-lf-[A-Za-z0-9\-]{8,}",                       # Langfuse public key
    r"eyJ[A-Za-z0-9_-]{10,}(?:\.[A-Za-z0-9_=-]{4,}){0,2}",  # JWT: base64 of "{"
)
GENERIC_SK = VENDOR_PATTERNS[0]
_GOOGLE_PREFIXES = ("GOCSPX-", "ya29.", "1//0")
# Prefixes no identifier is spelled with, so a match glued to a word by ``-``/``_`` is still a key.
_UNMISTAKABLE_PREFIXES = (*_GOOGLE_PREFIXES, "eyJ")  # eyJ: base64 of '{"', a JWT header


def literal_prefix(pattern: str) -> str:
    for i, ch in enumerate(pattern):
        if ch in "[(\\.?*+|{^$":
            return pattern[:i]
    return pattern


VENDOR_LITERALS: tuple[str, ...] = tuple(literal_prefix(p) for p in VENDOR_PATTERNS)


def _last_char_class(pattern: str) -> str | None:
    last, i = None, 0
    while i < len(pattern):
        if pattern[i] == "\\":
            i += 2
            continue
        if pattern[i] == "[":
            j = i + 1 + (pattern[i + 1:i + 2] == "^")
            j += pattern[j:j + 1] == "]"
            while j < len(pattern) and pattern[j] != "]":
                j += 2 if pattern[j] == "\\" else 1
            last, i = pattern[i:j + 1], j + 1
            continue
        i += 1
    return last


def trailing_guard(pattern: str) -> str:
    """A following alphanumeric always ends the match early; ``_``/``-`` only when the body admits them."""
    body = _last_char_class(pattern)
    try:
        seps = "".join(c for c in "_-" if re.fullmatch(body, c)) if body else None
    except re.error:
        seps = None
    return r"(?![A-Za-z0-9_-])" if seps is None else f"(?![A-Za-z0-9{seps}])"


def _unbounded_at(pattern: str, j: int) -> bool:
    if j >= len(pattern):
        return False
    if pattern[j] in "*+":
        return True
    if pattern[j] == "{":
        k = pattern.find("}", j)
        body = pattern[j + 1:k] if k != -1 else ""
        return body[:-1].isdigit() and body.endswith(",")
    return False


def pattern_structure(pattern: str) -> tuple[bool, bool]:
    """``(top_level_alternation, nested_unbounded_repeat)``: in ``ab|.*`` the literal prefix binds one
    branch only, and ``(a+)+`` backtracks catastrophically. Structural only."""
    top = nested = False
    stack = [False]
    i = 0
    while i < len(pattern):
        ch = pattern[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "[":
            i += 2 if pattern[i + 1:i + 2] == "]" else 1
            while i < len(pattern) and pattern[i] != "]":
                i += 2 if pattern[i] == "\\" else 1
        elif ch == "(":
            stack.append(False)
        elif ch == ")":
            inner = stack.pop() if len(stack) > 1 else False
            nested = nested or (inner and _unbounded_at(pattern, i + 1))
            stack[-1] = stack[-1] or inner
        elif ch == "|" and len(stack) == 1:
            top = True
        elif _unbounded_at(pattern, i):
            stack[-1] = True
            if ch == "{":
                i = pattern.find("}", i)
        i += 1
    return top, nested


@functools.cache
def vendor_matcher(patterns: tuple[str, ...]) -> re.Pattern[str]:
    """One scan for every grammar; branches grouped by their literal first char."""
    by_first: dict[str, list[str]] = {}
    for p in patterns:
        by_first.setdefault(p[0], []).append(f"(?:{p[1:]}){trailing_guard(p)}")
    body = "|".join(f"{re.escape(c)}(?:{'|'.join(rest)})" for c, rest in by_first.items())
    return re.compile(r"(?<![A-Za-z0-9])(" + body + r")")


@functools.cache
def literal_gate(literals: tuple[str, ...]) -> re.Pattern[str]:
    by_first: dict[str, set[str]] = {}
    for lit in literals:
        by_first.setdefault(lit[0], set()).add(re.escape(lit[1:]))
    return re.compile("|".join(f"{re.escape(c)}(?:{'|'.join(sorted(r, key=len, reverse=True))})"
                               for c, r in by_first.items()))


def label_of(token: str, literals: tuple[str, ...]) -> str:
    return max((lit for lit in literals if token.startswith(lit)), key=len, default="")


_WORD_CHUNK = r"[a-z]{2,20}|[0-9]{2,4}|v[0-9]{1,3}"


def reads_as_words(body: str) -> bool:
    """``learn-extra``, ``prod-deployment-01``: separated lowercase words and short numbers, one of
    them a 3+ letter word. Key material mixes case and digits inside a chunk or runs unseparated."""
    chunks = [c for c in re.split(r"[-_.]", body) if c]
    return (len(chunks) >= 2 and any(len(c) >= 3 and c.isalpha() for c in chunks)
            and all(rx(_WORD_CHUNK).fullmatch(c) for c in chunks))


def is_opaque(token: str) -> bool:
    """A 16+ alphanumeric run mixing two of lower, upper and digit."""
    for m in rx(r"[A-Za-z0-9]{16,}+").finditer(token):
        run = m.group(0)
        if not ((run.isalpha() and (run.islower() or run.isupper())) or run.isdigit()):
            return True
    return False


def token_is_benign(token: str, label: str, glued: bool) -> bool:
    """A vendor-shaped match that is a word, not a key: a slug body (``sk-learn-extra``), or a
    non-opaque match glued to an identifier by ``-``/``_`` (``backup-sk-prod``)."""
    if reads_as_words(token[len(label):]):
        return True
    return glued and not token.startswith(_UNMISTAKABLE_PREFIXES) and not is_opaque(token)


# --- masks -------------------------------------------------------------------------------------

_DISPLAY_CONTROL = r"[\x00-\x1f\x7f\x80-\x9f\u200b-\u200f\u202a-\u202e\u2060-\u2064]"
BLOCK_TEXT = "[REDACTED PRIVATE KEY]"  # what a private key block becomes

# A value that IS an earlier mask: re-masking it would erase what it keeps visible (vendor label,
# scheme word) and break idempotence.
_MASK_TOKEN = (r"\*{3}|«redacted[^»\s]{0,40}»|\[REDACTED(?: PRIVATE KEY\])?|\[redacted[\w-]{0,20}\]"
               r"|[^\n]{6}\.\.\.[^\n]{4}")


def mask_secret(value: str, *, head: int = 4, tail: int = 4, floor: int = 12,
                placeholder: str = "***", empty: str = "") -> str:
    """Display mask (``sk-p...7890``); shorter than ``floor`` after control stripping -> ``placeholder``."""
    value = rx(_DISPLAY_CONTROL).sub("", value) if value else value
    if not value:
        return empty
    return placeholder if len(value) < floor else f"{value[:head]}...{value[-tail:]}"


def is_mask(value: str) -> bool:
    return rx(_MASK_TOKEN).fullmatch(value) is not None


def starts_with_mask(value: str) -> bool:
    m = rx(_MASK_TOKEN).match(value)
    return m is not None and (m.end() == len(value) or value[m.end()].isspace())


# --- secret-bearing names ----------------------------------------------------------------------

_KEY_KEYWORD = (r"(?:api|auth|access|refresh|session|secret)[ _.\\-]?(?:key|token)"
                r"|token|secret|passwd|password|pass|pw|credential|auth|key")
_STRONG_KEY_KEYWORD = (r"(?:api|auth|access|refresh|session|id|bearer)[ _.\\-]?(?:key|token)"
                       r"|key[ _.\\-]?material|secret|passwd|password|pass|pw|credential|auth|bearer")
_PASSWORD_KEY = r"passwd|password|pass|pw"
SECRET_CFG_NAMES = r"(?:api[ _.\-]?key|token|secret|passwd|password|credential|auth)"
YAML_CFG_NAMES = (r"(?:api[ _.\-]?key|token|secret|passwd|password|credential"
                  r"|client[ _.\-]?key[ _.\-]?data|(?:private|signing|encryption|master|hmac)[ _.\-]?key)")
LINE_GUTTER = r"(?:[0-9]+(?:[|:\-]|\t)[ \t]*)?"  # read_file ``5|``, grep ``6:``/``7-``, cat -n ``8\t``
_KEY_SECRET_QUALIFIERS = frozenset({"secret", "private", "signing", "encryption", "encrypt", "master",
                                    "hmac", "symmetric", "access"})


def _word_start(s: str, i: int) -> bool:
    if i == 0:
        return True
    prev, cur = s[i - 1], s[i]
    if not prev.isalpha() or (cur.isupper() and prev.islower()):
        return True
    return cur.isupper() and prev.isupper() and i + 1 < len(s) and s[i + 1].islower()


def _word_end(s: str, j: int, *, plural: bool = True) -> bool:
    if j >= len(s):
        return True
    cur = s[j]
    if not cur.isalpha() or (cur.isupper() and s[j - 1].islower()):
        return True
    return plural and cur in "sS" and _word_end(s, j + 1, plural=False)


def has_word_keyword(key: str, pattern: str) -> bool:
    return any(_word_start(key, m.start()) and _word_end(key, m.end())
               for m in rx(pattern, re.IGNORECASE).finditer(key))


def has_password_keyword(key: str) -> bool:
    """``password``/``passwd`` ending a word wherever it starts (``dbpassword``, not ``passwordless``)."""
    return any(_word_end(key, m.end()) for m in rx(r"passwd|password", re.IGNORECASE).finditer(key))


def is_glued_credential_env(key: str) -> bool:
    """Tool-defined names with no separator before the keyword: libpq, MySQL, sshpass."""
    return rx(r"PGPASSWORD|MYSQL_PWD|SSHPASS", re.IGNORECASE).fullmatch(key.strip("\"'")) is not None


def key_has_secret_keyword(key: str) -> bool:
    """``API_KEY``/``DB_PW`` count, ``KEYBOARD``/``secretary`` do not."""
    return has_word_keyword(key, _KEY_KEYWORD) or has_password_keyword(key) or is_glued_credential_env(key)


def _key_words(key: str) -> list[str]:
    spaced = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", key)
    return [w for w in re.split(r"[^A-Za-z0-9]+", spaced.lower()) if w]


def is_qualified_key_name(key: str) -> bool:
    """``aws_secret_access_key``, ``privateKey``, ``signing_key``; not ``key``, ``public_key``, ``hotkey``."""
    words = _key_words(key)
    return len(words) >= 2 and words[-1] == "key" and any(w in _KEY_SECRET_QUALIFIERS for w in words[:-1])


_REPR_SECRET_KEYS = frozenset({
    "access_token", "refresh_token", "id_token", "auth_token", "token", "api_key", "apikey", "client_secret",
    "secret", "password", "passwd", "private_key", "credential", "credentials", "authorization", "bearer",
    "secret_value", "raw_secret", "secret_input", "key_material"})
_REPR_ENV_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_PASSWD", "_CREDENTIAL", "_CREDENTIALS")
_REPR_SUFFIXES = ("apikey", "api_key", "token", "secret", "password", "passwd", "credential", "credentials")


def is_secret_field_name(key: object) -> bool:
    """A mapping field named ``key`` holds a credential (exact names and credential suffixes only, so
    ``token_count``/``password_policy`` stay readable)."""
    if not isinstance(key, str):
        return False
    folded = key.casefold()
    return (folded in _REPR_SECRET_KEYS or (key.isupper() and key.endswith(_REPR_ENV_SUFFIXES))
            or folded.endswith(_REPR_SUFFIXES) or is_qualified_key_name(key))


_KEY_QUALIFIED_NAME = (r"[\w.\-]*(?:secret|private|signing|encryption|encrypt|master|hmac|symmetric|access)"
                       r"[_.\-]?(?:key|Key|KEY)")
JSON_KEY_NAMES = (r"(?:api_?[Kk]ey|token|secret|password|pgpassword|mysql_pwd|sshpass|access_token|refresh_token"
                  r"|auth_token|bearer|secret_value|raw_secret|secret_input|key_material"
                  rf"|client[_.\-]?key[_.\-]?data|{_KEY_QUALIFIED_NAME})")
_VALUE_SUFFIX = r"[_.\-]?(?:value|Value|VALUE)$"


def is_json_listed_key(key: str) -> bool:
    return rx(JSON_KEY_NAMES, re.IGNORECASE).fullmatch(key) is not None


def is_numeric_secret_key(key: str) -> bool:
    return is_json_listed_key(key) or is_secret_field_name(re.sub(_VALUE_SUFFIX, "", key))


# --- value gates -------------------------------------------------------------------------------

_ENV_LOOKUP = r"^(?:os\.(?:getenv|environ)|process\.env|\$ENV\{)"
SHELL_VAR_REF = r"\$(?:\{[A-Za-z_]\w*[^}]*\}|[A-Za-z_]\w*)"
_PATH_OR_VAR = rf"^(?:{SHELL_VAR_REF}|\$\(|~|/)(?:[\w./:-]|{SHELL_VAR_REF})*$"
_OPAQUE_PATH_SEGMENT = r"(?=[^.]*[a-z])(?=[^.]*[A-Z])(?=[^.]*[0-9])[^.]{16,}"
_CONFIG_LITERALS = frozenset({"true", "false", "yes", "no", "on", "off", "null", "none"})
_AUTH_SCHEMES = frozenset({"basic", "bearer", "digest", "negotiate", "ntlm", "oauth", "oauth2", "token", "plain",
                           "login", "scram", "md5", "trust", "peer", "ident", "jwt", "apikey", "api_key", "header",
                           "query", "cookie", "session", "kerberos", "gssapi", "sasl"})
_CONFIG_PLACEHOLDER = (r"<[a-z]+(?:[ _-][a-z]+)+>|<(?:key|token|secret|password|value)>"
                       r"|true|false|yes|no|null|none|default")
DSN_PW_PLACEHOLDER = r"<(?:[a-z][a-z_ -]*|[A-Z][A-Z_ -]*)>|\$\{?[A-Z_][A-Z0-9_]*\}?|%[A-Z_][A-Z0-9_]*%"
_USERINFO_PLACEHOLDER_WORDS = frozenset({"password", "passwd", "pass", "pw", "pwd", "secret", "token"})


def is_env_lookup(value: str) -> bool:
    return rx(_ENV_LOOKUP).match(value) is not None


def looks_opaque(value: str) -> bool:
    """Credential-shaped, so ``token``/``key`` values like ``CPU`` or ``local`` are not masked."""
    if len(value) >= 16 and rx(r"[A-Fa-f0-9]+").fullmatch(value):
        return True
    if len(value) >= 20 and rx(r"[A-Za-z0-9_./+=-]+").fullmatch(value):
        return True
    if len(value) < 12:
        return False
    return sum(bool(re.search(p, value)) for p in (r"[a-z]", r"[A-Z]", r"[0-9]")) >= 2


def is_path_reference(value: str) -> bool:
    """``$VAR``/``$(cmd`` always; a ``/``/``~`` path only while no segment looks like key material."""
    return (rx(_PATH_OR_VAR).match(value) is not None and (
        value[0] == "$" or not any(rx(_OPAQUE_PATH_SEGMENT).fullmatch(s) for s in value.split("/"))))


def should_redact_assignment(key: str, value: str, *, check_keyword: bool) -> bool:
    """The shared gate for ``KEY=value``-shaped pairs: references, literals and earlier masks stay;
    a credential-naming key masks any literal, a weak one (``token``, ``key``) only opaque values."""
    # A block mask glued into a value was masked already: the private key spanned lines, so what
    # follows it on the line was never part of the value (a second pass must read as the first).
    value = value.partition(BLOCK_TEXT[:9])[0]
    if not value or is_env_lookup(value) or is_mask(value) or value.startswith("«redacted"):
        return False
    if value.lower() in _CONFIG_LITERALS:
        return False
    if check_keyword and not key_has_secret_keyword(key):
        return False
    password_key = has_word_keyword(key, _PASSWORD_KEY) or has_password_keyword(key)
    if not password_key and (is_path_reference(value) or value.lower() in _AUTH_SCHEMES):
        return False  # ``SSH_AUTH_SOCK=$HOME/.ssh/agent.sock``, ``auth=basic``: configuration
    return (password_key or has_word_keyword(key, _STRONG_KEY_KEYWORD) or is_glued_credential_env(key)
            or (is_qualified_key_name(key) and not rx(_CONFIG_PLACEHOLDER, re.IGNORECASE).fullmatch(value))
            or looks_opaque(value))


def password_key(key: str) -> bool:
    return has_word_keyword(key, _PASSWORD_KEY) or has_password_keyword(key)


def is_userinfo_placeholder(password: str) -> bool:
    """A template (``{pw}``), docs placeholder (``<password>``, ``${PW}``) or field name."""
    return ((password.startswith("{") and password.endswith("}"))
            or rx(DSN_PW_PLACEHOLDER).fullmatch(password) is not None
            or password.casefold() in _USERINFO_PLACEHOLDER_WORDS)


# A header value that only names where a credential lives (env or template reference, a read-only
# secret lookup, a docs placeholder) holds no secret bytes; masking it corrupts the command.
_NAME_PATH = r"[A-Za-z_$][\w$]*(?:\.[A-Za-z_$][\w$]*)*"
_SECRET_READERS = (
    "cat", "printenv", "op read", "op item get", "pass show", "gopass show", "gcloud secrets versions access",
    "gcloud auth print-access-token", "gcloud auth print-identity-token",
    "gcloud auth application-default print-access-token", "gh auth token", "vault kv get", "vault read",
    "vault print token", "security find-generic-password", "security find-internet-password",
    "secret-tool lookup")
_READER = "(?:{})(?![\\w.-])".format("|".join(re.escape(op).replace("\\ ", "[ \\t]+") for op in _SECRET_READERS))
_READER_ARG_CHAR = r"(?:[^()<>|&;$`=\s]|\$(?:\{[A-Za-z_]\w*\}|[A-Za-z_]\w*+))"
_READER_ARGS = (rf"(?:[ \t]+(?:-{_READER_ARG_CHAR}*+(?:={_READER_ARG_CHAR}*+)?|(?!-){_READER_ARG_CHAR}++)){{0,24}}"
                r"[ \t]*")
_TEMPLATE_PATH = rf"\.?{_NAME_PATH}(?:\[\s*(?:'[\w.-]+'|\"[\w.-]+\"|\d+)\s*\])*"
_TEMPLATE_BODY = rf"\s*{_TEMPLATE_PATH}(?:\s*\|\s*{_NAME_PATH})*\s*"
REFERENCE_VALUE = (
    rf"(?:(?P<name>\\?\$\{{(?:env:)?{_NAME_PATH}\}}"
    r"|\$[A-Z_][A-Z0-9_]*|\$env:[A-Za-z_]\w*"
    r"|\{[A-Za-z_][\w.]*\}|%(?:\([A-Za-z_]\w*\))?s|%[A-Z_][A-Z0-9_]*%"
    r"|(?:\$env|process\.env|import\.meta\.env)\.[A-Za-z_]\w*)"
    rf"|\$\({_READER}{_READER_ARGS}\)"
    rf"|\$?\{{\{{(?:{_TEMPLATE_BODY}\}}\}}|\.?(?:{_NAME_PATH})?)|<[A-Za-z][\w.-]*>"  # Jinja, ``${{ }}`` Actions
    r")[`)\]},;]*")


def _is_reference(m: re.Match[str] | None) -> bool:
    return m is not None and (m.group("name") is not None or not any(
        len(run) >= 16 or not run.isalpha() for run in rx(r"[A-Za-z0-9]{8,}").findall(m.group(0))))


def is_reference_value(value: str) -> bool:
    return _is_reference(rx(REFERENCE_VALUE).fullmatch(value.strip().strip("\"'")))


def reference_at(text: str, pos: int) -> bool:
    m = rx(REFERENCE_VALUE).match(text, pos)
    return _is_reference(m) and (m.end() == len(text) or text[m.end()] in " \t\r\n\"'")


# --- URL parameter names -----------------------------------------------------------------------

SENSITIVE_QUERY_PARAMS = frozenset({
    "access_token", "refresh_token", "id_token", "token", "api_key", "apikey", "client_secret", "password",
    "auth", "jwt", "session", "secret", "key", "code", "signature", "x-amz-signature", "x-goog-signature",
    "sig", "usertoken"})


def _decode_param_name(name: str) -> str:
    from urllib.parse import unquote_plus
    for _ in range(3):
        decoded = unquote_plus(name)
        if decoded == name:
            break
        name = decoded
    return name


def canonical_url_param_name(name: str) -> str:
    folded = _decode_param_name(name).casefold()
    return folded if folded in SENSITIVE_QUERY_PARAMS else folded.replace("-", "_")


def is_sensitive_url_param(name: str) -> bool:
    """The URL-only names plus every name the JSON field rule masks, so both agree."""
    if canonical_url_param_name(name) in SENSITIVE_QUERY_PARAMS:
        return True
    decoded = _decode_param_name(name).replace("-", "_")
    return is_json_listed_key(decoded) or is_secret_field_name(re.sub(_VALUE_SUFFIX, "", decoded))


SECRET_HEADER_NAME_LIST = ("x-api-key", "x-goog-api-key", "api-key", "apikey", "x-api-token", "x-auth-token",
                           "x-access-token")
SECRET_HEADER_NAMES = rf"(?:{'|'.join(SECRET_HEADER_NAME_LIST)})"
