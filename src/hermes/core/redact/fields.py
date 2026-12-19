"""Rules that recognise a credential by the name it is stored under: ``KEY=value``, JSON and YAML
fields, Python reprs, command-line flags, HTTP headers, connection strings and credential stores.

A bare keyword never classifies a value: the value must pass the shared gate in ``vocab``
(``should_redact_assignment``), so ``fn(api_key=api_key)`` and ``auth=basic`` stay as written.
"""

import json
import re
from collections.abc import Iterator

from hermes.core.redact.shapes import FULL, PARTIAL, Hit, line_bounds
from hermes.core.redact.vocab import (
    DSN_PW_PLACEHOLDER,
    LINE_GUTTER,
    SECRET_CFG_NAMES,
    SECRET_HEADER_NAME_LIST,
    SECRET_HEADER_NAMES,
    SHELL_VAR_REF,
    YAML_CFG_NAMES,
    has_password_keyword,
    has_word_keyword,
    is_env_lookup,
    is_json_listed_key,
    is_mask,
    is_numeric_secret_key,
    is_reference_value,
    is_secret_field_name,
    is_userinfo_placeholder,
    key_has_secret_keyword,
    looks_opaque,
    reference_at,
    rx,
    should_redact_assignment,
    starts_with_mask,
)

_I, _M = re.IGNORECASE, re.MULTILINE

# --- KEY=value -----------------------------------------------------------------------------------

# ``==``, ``=>`` and the ``=~ /re/`` match operator are not assignments; ``KEY=~/path`` is.
_ASSIGN = (r"(?<![A-Za-z0-9_.\-$])(?P<key>[A-Za-z0-9_.\-]++(?:(?<=(?i:api)) (?=(?i:key))[A-Za-z0-9_.\-]++)?+)"
           r"(?P<sep>[ \t]*+=(?![=>]|~[ \t])[ \t]*+)")  # ``API Key = …`` as INI files spell it
_ANCHOR = rf"[ \t]*{LINE_GUTTER}(?:export[ \t]+)?"
_LOWER_SUFFIX = r".*_(?:key|pass|pw|token|secret|password|passwd|credential|auth)"
_CODE_KEYWORDS = frozenset({"none", "null", "true", "false", "nil", "undefined"})
_COMMAND_KEYS = frozenset({"credential_process"})  # AWS: names a helper command, not a credential


def _value_at(text: str, pos: int, stop: str) -> tuple[int, int, int, int]:
    """``(start, end, inner_start, inner_end)`` of the value at ``pos``: a quoted string closed on its
    line (inner excludes the quotes), else a run of characters outside ``stop``."""
    if pos < len(text) and text[pos] in "\"'":
        q = text[pos]
        m = rx(r'"((?:\\.|[^"\\\n])*+)"' if q == '"' else r"'([^'\n]*+)'").match(text, pos)
        if m:
            return pos, m.end(), pos + 1, m.end() - 1
    m = rx(f"[^{stop}]*+").match(text, pos)
    end = m.end()
    # Trailing call/list punctuation closes the expression, not the value: ``fn(token=abc, x)``.
    while end > pos and text[end - 1] in ",;)]}" and (end == len(text) or text[end].isspace()):
        end -= 1
    return pos, end, pos, end


def _key_names_secret_spaced(name: str, dotted: bool) -> bool:
    if not dotted:
        return bool(rx(SECRET_CFG_NAMES, _I).search(name)) and "." not in name
    first, last = name.find("."), name.rfind(".", 0, len(name) - 1)
    return bool((first > 0 and rx(SECRET_CFG_NAMES, _I).search(name, first + 1))
                or (last > 0 and rx(SECRET_CFG_NAMES, _I).search(name, 0, last)))


def _code_expression(key: str, value: str) -> bool:
    """``getpass.getpass(...)``, ``self.x``, ``None``, ``secret;``: code, not a config value."""
    if any(c in value for c in "([{") or value.endswith(";") or value.casefold() in _CODE_KEYWORDS:
        return True
    if value.casefold() == re.split(r"[^\w$-]", key)[-1].casefold() or not looks_opaque(value):
        return True
    return bool(rx(r"[A-Za-z_$][\w$]*+(?:\.[A-Za-z_$][\w$]*+)*+").fullmatch(value)) and (
        "." in value or not any(c.isdigit() for c in value))


def _spaced_ok(key: str, value: str, quoted: bool) -> bool:
    name = re.split(r"[^\w-]", key)[-1].replace("-", "_")
    if quoted:
        return value.casefold() != name.casefold() and (
            is_secret_field_name(name) or (not any(c.isspace() for c in value) and looks_opaque(value)))
    return not _code_expression(key, value)


def assignments(text: str) -> Iterator[Hit]:
    """Environment, dotted-config and line-anchored ``key=value`` pairs, adjacent or spaced; the
    value is masked whole (the non-reusable sentinel in file content)."""
    if "=" not in text:
        return
    ls = le = anchor_end = -1
    skip_until, has_url = 0, False
    for m in rx(_ASSIGN).finditer(text):
        key, sep = m.group("key"), m.group("sep")
        if m.start() < skip_until or not rx(r"[A-Za-z]").search(key) or key.endswith("."):
            continue
        if m.start() > le:  # one line at a time: a long line holds many matches
            ls, le = line_bounds(text, m.start())
            has_url = "://" in text[ls:le]
            lead = rx(_ANCHOR).match(text, ls)
            anchor_end = lead.end() if lead else ls
        anchored = m.start() <= anchor_end and rx(_ANCHOR).fullmatch(text, ls, m.start()) is not None
        dotted, spaced = "." in key, sep != "="
        upper = rx(r"[A-Z0-9_]+").fullmatch(key) is not None
        env = upper or (not has_url and rx(_LOWER_SUFFIX, _I).fullmatch(key) is not None)
        cfg = not has_url and not spaced and (dotted or anchored) and _key_names_secret_spaced(key, dotted)
        if not (env or cfg or (spaced and not has_url and (dotted or anchored))):
            continue
        start, end, istart, iend = _value_at(text, m.end(), r"\s" if env else r"\s&")
        skip_until = end  # a ``k=v`` inside this value is part of the value
        value = text[istart:iend]
        if not value or value == key or not should_redact_assignment(key, value, check_keyword=True):
            continue
        if starts_with_mask(text[istart:min(le, istart + 64)]):  # a mask is at most 52 characters
            continue  # an earlier mask whose kept tail ends in punctuation (``Noneou...one;``) is not a new value
        if key.lower() in _COMMAND_KEYS and rx(_INI_SECTION, _M).search(text, 0, m.start()):
            continue  # under an INI section (an AWS profile) it names a helper command
        if not (env or cfg):  # spaced config: the value must end its line and read as config
            quoted = istart != start
            tail = text[end:le]
            if not (_key_names_secret_spaced(key, dotted) and _spaced_ok(key, value, quoted)
                    and rx(r"[ \t]*+(?:(?:[;,#]|//).*)?\r?" if quoted else r"(?:[ \t]++[#;].*)?[ \t]*+\r?").fullmatch(tail)):
                continue
        yield Hit(istart, iend, FULL)


def env_dump_lines(text: str) -> Iterator[Hit]:
    """Script output lines that are whole ``NAME=value`` dumps: the value is the rest of the line.
    A line whose first name holds no secret is read as inline assignments (``FOO=bar TOKEN=…``)."""
    for m in rx(r"^(?:export[ \t]+)?([A-Z][A-Z0-9_]*)=(\S.*)$", _M).finditer(text):
        value, start = m.group(2).rstrip("\r"), m.start(2)
        if len(value) > 1 and value[0] in "'\"" and value[-1] == value[0]:
            value, start = value[1:-1], start + 1
        if should_redact_assignment(m.group(1), value, check_keyword=True) and not is_reference_value(value):
            yield Hit(start, start + len(value), PARTIAL)
            continue
        for inline in rx(r"(?<=[ \t])([A-Z][A-Z0-9_]*)=([^\s'\"]++)").finditer(text, m.start(2), m.end(2)):
            if should_redact_assignment(inline.group(1), inline.group(2), check_keyword=True):
                yield Hit.at(inline.span(2), PARTIAL)


# --- JSON, YAML, repr ----------------------------------------------------------------------------

_JSON_FIELD = r'"(?P<key>[A-Za-z0-9_.\-]{1,128}+)"\s*+:\s*+"(?P<val>(?:[^"\\\n]|\\.)*+)"'
_JSON_FIELD_ESC = r'(?P<q>\\++)"(?P<key>[A-Za-z0-9_.\-]{1,128}+)(?P=q)"\s*+:\s*+(?P=q)"(?P<val>[^"\\\n]++)(?P=q)"'
_HEADER_JSON_OPEN = rf'"(?:{SECRET_HEADER_NAMES}|(?:Set-)?Cookie)"\s*+:\s*+"(?P<val>(?:\\[^\r\n]|[^"\\\r\n])*+\\?)(?=\r?\n|\Z)'
_YAML = (rf"^[ \t]*+{LINE_GUTTER}(?P<key>[A-Za-z0-9_.\-]*{YAML_CFG_NAMES}[A-Za-z0-9_.\-]*+):[ \t]*+"
         r"(?P<val>\"(?:\\[^\r\n]|[^\"\\\r\n])*\"|'(?:''|[^'\r\n])*'|['\"][^\r\n]*|[^\s&]++)")
_REPR = (r"'(?P<key>[A-Za-z_][A-Za-z0-9_]*)'\s*:\s*(?:[bB]?'(?P<sv>(?:\\.|[^'\\\n])+)'"
         r"|[bB]?\"(?P<dv>(?:\\.|[^\"\\\n])+)\")")
_NUMERIC = (r"(?<!\\)(?P<o>\\*+)(?P<q>[\"'])(?P<key>[A-Za-z0-9_.\-]{1,128}+)(?P<c>\\*+)(?P=q)\s*+:\s*+"
            r"(?P<num>-?\d[\d.eE+\-]*+)(?![\w.])")


def cookie_value_is_credential(value: str, *, qualified: bool = False) -> bool:
    """A ``name=value`` cookie payload or an opaque token; ``getCookie()`` and ``None`` are code."""
    if value.startswith("«redacted") or is_mask(value):
        return False
    key = "session_token" if qualified else "cookie"
    return ("=" in value and not value.startswith("$")) or should_redact_assignment(key, value, check_keyword=False)


def _json_secret(key: str, value: str) -> bool:
    folded = key.casefold()
    if folded in SECRET_HEADER_NAME_LIST:
        return not (is_mask(value) or value.startswith("«redacted") or is_env_lookup(value)
                    or rx(SHELL_VAR_REF).fullmatch(value))
    if folded in ("cookie", "set-cookie"):
        return cookie_value_is_credential(value)
    if is_json_listed_key(key):
        return should_redact_assignment(key, value, check_keyword=False)
    if not (has_word_keyword(key, YAML_CFG_NAMES) or has_password_keyword(key)):
        return False
    if rx(DSN_PW_PLACEHOLDER).fullmatch(value) or not should_redact_assignment(key, value, check_keyword=True):
        return False
    return is_secret_field_name(re.sub(r"[_.\-]?(?:value|Value|VALUE)$", "", key))


def _decoded(raw: str) -> str:
    if "\\" not in raw:
        return raw
    try:
        return json.loads(f'"{raw}"')
    except ValueError:
        return raw


def json_fields(text: str) -> Iterator[Hit]:
    if ":" not in text or '"' not in text:
        return
    for m in rx(_JSON_FIELD).finditer(text):
        if m.group("val") and _json_secret(m.group("key"), _decoded(m.group("val"))):
            yield Hit.at(m.span("val"), PARTIAL, None, _decoded(m.group("val")))
    if '\\"' in text:
        for m in rx(_JSON_FIELD_ESC).finditer(text):
            if _json_secret(m.group("key"), m.group("val")):
                yield Hit.at(m.span("val"), PARTIAL)
    for m in rx(_HEADER_JSON_OPEN, _I | _M).finditer(text):  # truncated header value: fail closed
        if m.group("val"):
            yield Hit.at(m.span("val"), PARTIAL)


def numeric_fields(text: str) -> Iterator[Hit]:
    """A bare number under a credential key (YAML loads an all-digit key as int): quote and mask."""
    if ":" not in text:
        return
    for m in rx(_NUMERIC).finditer(text):
        o, q, c = m.group("o"), m.group("q"), m.group("c")
        if len(c) <= len(o) and is_numeric_secret_key(m.group("key")):
            yield Hit.at(m.span("num"), FULL, f"{c}{q}***{c}{q}")


def repr_fields(text: str) -> Iterator[Hit]:
    """Python mapping reprs (``{'API_KEY': '…'}``), fully masked: an escaped atom cut by a head/tail
    mask could leave an unbalanced quote."""
    if ":" not in text or "'" not in text:
        return
    for m in rx(_REPR).finditer(text):
        g = "sv" if m.group("sv") is not None else "dv"
        value = m.group(g)
        if (is_secret_field_name(m.group("key")) and not is_env_lookup(value)
                and "***" not in value and not value.startswith("«redacted")):
            yield Hit.at(m.span(g), FULL, "***")


def yaml_fields(text: str) -> Iterator[Hit]:
    if ":" not in text:
        return
    for m in rx(_YAML, _I | _M).finditer(text):
        ls, le = line_bounds(text, m.start())
        if "://" in text[ls:le]:
            continue
        value = m.group("val")
        quote = value[0] if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0] else ""
        inner = value[1:-1] if quote else value
        rest = inner if quote else text[m.start("val"):le].rstrip()
        named = quote or ("-" not in rest and is_reference_value(rest))
        if (quote and not inner) or (named and (rx(DSN_PW_PLACEHOLDER).fullmatch(rest)
                                                or (rest[:2] == "{{" and rest[-2:] == "}}"))):
            continue
        if should_redact_assignment(m.group("key"), inner, check_keyword=True):
            s = m.start("val") + len(quote)
            yield Hit(s, s + len(inner), PARTIAL)


def diagnostic_lines(text: str) -> Iterator[Hit]:
    """Repr fields on pytest assertion (``E   …``) and final exception lines of command output."""
    if ":" not in text:
        return
    for m in rx(r"^(?:[ \t]*E[ \t]{2,}|(?:[A-Za-z_]\w*\.)*[A-Za-z_]\w*(?:Error|Exception|Warning):[ \t]*)(.*)$",
                _M).finditer(text):
        body = m.group(1)
        for h in (*repr_fields(body), *numeric_fields(body)):
            yield h._replace(start=h.start + m.start(1), end=h.end + m.start(1))


# --- cookies, labelled dumps, credential stores --------------------------------------------------

_COOKIE_ASSIGN = (
    r"(?<![\w?&])(?P<k>(?:[A-Za-z0-9]+_)*+cookie\s*=(?!=)\s*)"
    r"(?:(?P<q>[\"'])(?P<quoted>(?:(?!(?P=q))[^\\\r\n]|\\.)*)(?P=q)"
    r"(?P<tail>(?:\\.|'[^'\r\n]*+'|\"[^\"\s\\,:{}\[\]]*+\"|[^\s\"'\\;&|<>(),]++)*+)"
    r"|(?P<bare>(?:[^\s\"'`\\;,&|<>()]|&(?![&\s]|$)|;(?=[!#$%'*+\-.^_|~0-9A-Za-z]+=))+))")
_LABELLED = (
    rf"^[ \t]{{0,64}}{LINE_GUTTER}(?:db[ \t]{{1,8}})?field[ \t]{{1,8}}"
    rf"(?P<key>[A-Za-z0-9_.\-]{{0,64}}{YAML_CFG_NAMES}[A-Za-z0-9_.\-]{{0,64}})"
    r"(?P<sep>:[ \t]{0,16}(?:[A-Za-z][A-Za-z0-9_\[\],.]{0,63}[ \t]{0,16}=[ \t]{0,16}|(?=['\"])))"
    r"(?P<val>\"(?:\\[^\r\n]|[^\"\\\r\n])*+\"|'(?:''|[^'\r\n])*+'|['\"][^\r\n]*+"
    r"|<[^<>\r\n]{1,128}>|\$\{[^}\r\n]{1,128}\}|[^\s&]++)")


def cookie_assignments(text: str) -> Iterator[Hit]:
    if "ookie" not in text.lower():
        return
    for m in rx(_COOKIE_ASSIGN, _I).finditer(text):
        joined = m.group("q") is None or m.group("tail")
        span = (m.end("k"), m.end()) if joined else m.span("quoted")
        if cookie_value_is_credential(text[span[0]:span[1]], qualified="_" in m.group("k")):
            yield Hit.at(span, PARTIAL)


def labelled_fields(text: str) -> Iterator[Hit]:
    """``field password: CONCEALED = "v"`` script dumps (1Password Connect style)."""
    if ":" not in text or "field" not in text.lower():
        return
    for m in rx(_LABELLED, _I | _M).finditer(text):
        key, sep, value = m.group("key"), m.group("sep"), m.group("val")
        quote = value[0] if len(value) >= 2 and value[0] in "\"'" and value[-1] == value[0] else ""
        inner = value[1:-1] if quote else value
        if (not inner or rx(DSN_PW_PLACEHOLDER).fullmatch(inner) or (inner[:2] == "{{" and inner[-2:] == "}}")
                or not key_has_secret_keyword(key)):
            continue
        policy_key = "api_token" if "=" in sep and not has_password_keyword(key) else key
        if should_redact_assignment(policy_key, inner, check_keyword=True):
            s = m.start("val") + len(quote)
            yield Hit(s, s + len(inner), PARTIAL)


# A mask (``[REDACTED PRIVATE KEY]``) is not a section: a second pass must read what the first did.
_INI_SECTION = rf"^[ \t]*{LINE_GUTTER}\[(?!(?i:redacted)\b)[^\[\]\s][^\[\]\r\n]*\][ \t]*+$"
_INI_ASSIGN = (rf"^[ \t]*{LINE_GUTTER}(?P<key>[A-Za-z0-9_.\-]*+(?:(?<=api) (?=key)[A-Za-z0-9_.\-]*+)?+)"
               r"(?:[ \t]++D[ \t]*+|D[ \t]++|D(?=\S+[ \t]+[^\s#]))(?P<val>\S(?:[^\r\n]*\S)?)")
_NETRC_LINE = rf"^[ \t]*{LINE_GUTTER}((?:machine|default|login|account|port|password)\b[^\r\n]*)"
_NETRC_KEYWORDS = ("machine", "login", "password", "account", "port")
_PGPASS = rf"^[ \t]*{LINE_GUTTER}(?:[^:\s=#]*:){{2}}(?:[^:\s]*:){{2}}(\S[^\r\n]*)"
_NPMRC = r':_(?:authToken|auth|password)[ \t]*=[ \t]*(?!"?\$\{\w+\??\}"?[ \t\r]*$)(\S(?:[^\r\n]*\S)?)'


def credential_stores(text: str) -> Iterator[Hit]:
    """``.netrc``, ``.pgpass``, ``.npmrc`` and INI stores, for a source known to hold secrets: the
    value is a secret whatever it looks like. An AWS ``credential_process`` names a helper command."""
    section = rx(_INI_SECTION, _M).search(text)
    split = section.end() if section else len(text)
    for delim, lo, hi in (("=", 0, split), ("[=:]", split, len(text))):
        for m in rx(_INI_ASSIGN.replace("D", delim), _I | _M).finditer(text, lo, hi):
            key, value = m.group("key"), m.group("val")
            if key.lower() not in _COMMAND_KEYS and rx(SECRET_CFG_NAMES, _I).search(key) \
                    and should_redact_assignment(key, value, check_keyword=True):
                yield Hit.at(m.span("val"), PARTIAL)
    for m in rx(_NETRC_LINE, _M).finditer(text):
        keyword = prev = None
        for tok in rx(r'"(?:\\.|[^"\\\r\n])*"?|(?:\\.|\S)+').finditer(m.group(1)):
            value = tok.group(0)
            bare = value.lstrip("=:")
            if (keyword == "password" or (prev == "password" and value not in _NETRC_KEYWORDS)) \
                    and bare and not is_mask(bare) and not bare.startswith("«redacted"):
                yield Hit(m.start(1) + tok.start(), m.start(1) + tok.end(), PARTIAL)
            keyword = None if keyword else value if value in _NETRC_KEYWORDS else None
            prev = value
    for pattern in (_PGPASS, _NPMRC):
        for m in rx(pattern, _M).finditer(text):
            if not is_mask(m.group(1)) and not m.group(1).startswith("«redacted"):
                yield Hit.at(m.span(1), PARTIAL)


# --- command-line flags ----------------------------------------------------------------------------

_QUOTED_FLAG_VALUE = (r"\"(?:\\[\s\S]|[^\"\\]){1,512}+\"|'(?:'\\''|[^']){1,512}+'"
                      r"|[\"'][^\n]*+|\S+")
_FLAG_NAMES = (r"(?:password|passwd|passphrase|pass|token|api[-_]?key|apikey|client[-_]?secret|access[-_]?key"
               r"|account[-_]?key|auth[-_]?token|session[-_]?token|secret|bearer|credential)s?")
_CLI_FLAG = (rf"(?P<flag>(?:(?<![\w-])--|(?<![\w\-)}}\]])-){_FLAG_NAMES})(?P<sep>\s*=|\s+)"
             rf"(?P<value>{_QUOTED_FLAG_VALUE})")
_CLI_LOGIN_P = (r"(?P<flag>\b(?:docker|podman|nerdctl)\s+login\b[^\n;|&]*?\s-p\s*)"
                rf"(?P<sep>)(?P<value>{_QUOTED_FLAG_VALUE})")
_ARGV_ITEM_VALUE = r"\"(?!-)(?:\\.|[^\"\\\s]){1,512}+\"|'(?!-)(?:\\.|[^'\\\s]){1,512}+'"
_CLI_ARGV = (rf"(?P<flag>(?P<q>['\"])(?:--?{_FLAG_NAMES}"
             r"|(?:docker|podman|nerdctl)(?P=q)\s*,\s*(?P=q)login(?P=q)[^\n\])]*?(?P=q)-p)(?P=q))"
             rf"(?P<sep>\s*,\s*)(?P<value>{_ARGV_ITEM_VALUE})(?!\s*:)")
_CONNSTR_KEY = (
    r"(?P<flag>(?<![^;,?&'\"\s])(?:AccountKey|SharedAccessKey|(?P<sas>SharedAccessSignature))"
    r"(?:=|[ \t]*+=[ \t]*+(?=[A-Za-z+/]*[0-9])(?=[A-Za-z0-9+/]{16,}={0,2}(?![\w.(]))))(?P<sep>)"
    r"(?P<value>(?(sas)(?:(?!sig=)[^;\s'\"&),`|]++&)*+(?:sig=)?[^;\s'\"&),`|]*+|[^;\s'\"&]+))")
_FLAG_PLACEHOLDER = (r"(?:[A-Z][A-Z_]*|[a-z]{1,8}|[a-z]{1,8}_[a-z]{1,8}|[a-z]{1,8}[A-Z][a-z]{1,8})[\]).,:;]*"
                     r"|[-\[(<].*|[a-z][\w-]*=.*|\S*(?:xxx|XXX|\.\.\.)")


def _flag_hit(m: re.Match[str], kind: str) -> Hit | None:
    value = m.group("value")
    stripped = value.strip("'\"")
    if not stripped or is_mask(stripped.strip()):
        return None
    if stripped[0] in "$<{%" or stripped.isdigit():
        return None  # a variable reference or a timeout, not the credential
    if kind in ("flag", "argv"):
        word = stripped if kind == "argv" else value
        if "=" not in m.group("sep") and word[0] not in "'\"" and rx(_FLAG_PLACEHOLDER).fullmatch(word):
            return None  # ``--token TOKEN``, ``--password -h db``: a metavar or the next flag
        if (not rx(r"passwd|password|pass|pw", _I).search(m.group("flag"))
                and stripped.startswith(("/", "~", "./", "../"))
                and not any(rx(r"(?=[^.]*[a-z])(?=[^.]*[A-Z])(?=[^.]*[0-9])[^.]{16,}").fullmatch(s)
                            for s in stripped.split("/"))):
            return None  # ``--credentials ~/.config/creds.json`` names a file
    start = m.start("value") + len(value) - len(value.lstrip("'\""))
    return Hit(start, start + len(stripped), PARTIAL)  # the quotes stay


def cli_flags(text: str) -> Iterator[Hit]:
    """``--password=x``, ``--token x``, ``docker login -p x``, argv lists, Azure ``AccountKey=``."""
    gate = rx(r"-{1,2}[A-Za-z]").search(text)
    if gate and ("=" in text or " " in text):
        for m in rx(_CLI_FLAG, _I).finditer(text):
            if (h := _flag_hit(m, "flag")) is not None:
                yield h
    if rx(r"(?:docker|podman|nerdctl)\s+login\b", _I).search(text):
        for m in rx(_CLI_LOGIN_P).finditer(text):
            if (h := _flag_hit(m, "login")) is not None:
                yield h
    if gate and "," in text:
        for m in rx(_CLI_ARGV, _I).finditer(text):
            if (h := _flag_hit(m, "argv")) is not None:
                yield h
    if rx(r"AccountKey|SharedAccessKey|SharedAccessSignature", _I).search(text):
        for m in rx(_CONNSTR_KEY, _I).finditer(text):
            if (h := _flag_hit(m, "connstr")) is not None:
                yield h


# --- HTTP headers ---------------------------------------------------------------------------------

_SCHEME_WORD = r"(?:bearer|basic|bot|token|digest|negotiate|ntlm|oauth)(?=[`)\],.;:!?]*(?:[\s\"']|$))"
_AUTH_HEADER = (rf"(?:Proxy-)?Authorization:\s*(?!\\s[*+?])(?:`?[A-Za-z][\w.+-]*\s+)?(?!{_SCHEME_WORD})"
                r"(?P<val>[^\s\"']+)")
_CURL_H = r"(?:^|[ \t])(?:-H(?:(?:[ \t]|\\\r?\n)*|=)|--header(?:(?:[ \t]|\\\r?\n)+|=))"
_COOKIE_NAME = r"[!#$%&'*+\-.^_`|~0-9A-Za-z]+"
_HEADER_RULES: tuple[tuple[str, int, str], ...] = (
    # (pattern with a ``val`` group, flags, kind): kind ``line`` checks curl continuation and masks.
    (rf"^[ \t]*(?:[<>][ \t]+)?{SECRET_HEADER_NAMES}[ \t]*:[ \t]*(?P<val>[^\r\n]+)", _I | _M, "line"),
    (rf'{_CURL_H}"{SECRET_HEADER_NAMES}:[ \t]*(?P<val>(?:\\\r?\n|\\.|[^"\\\r\n])+)"', _I, "ref"),
    (rf"{_CURL_H}'{SECRET_HEADER_NAMES}:[ \t]*(?P<val>[^'\r\n]+)'", _I, "ref"),
    (rf"{_CURL_H}{SECRET_HEADER_NAMES}:(?P<val>(?:\\[^\r\n]|[^ \t\r\n;&|<>()$`\\])+)", _I | _M, "ref"),
    (rf"{SECRET_HEADER_NAMES}[ \t]*:[ \t]*(?P<val>(?:[<(&;|]+(?![\s;&|<>()]|$))?"
     r"(?:[^\s\"';&|<>()`\\]|[;&|](?![\s;&|<>()]|$))+)", _I, "inline"),
    (rf"^[ \t]*(?:[<>][ \t]+)?(?:Set-)?Cookie:[ \t]*(?P<val>{_COOKIE_NAME}=[^\r\n]*)", _I | _M, "line"),
    (rf'{_CURL_H}"(?:Set-)?Cookie:[ \t]*(?P<val>{_COOKIE_NAME}=(?:\\\r?\n|\\.|[^"\\\r\n])*)"', _I, "mask"),
    (rf"{_CURL_H}'(?:Set-)?Cookie:[ \t]*(?P<val>{_COOKIE_NAME}=[^'\r\n]*)'", _I, "mask"),
    (rf"{_CURL_H}(?:Set-)?Cookie:[ \t]*(?P<val>{_COOKIE_NAME}=(?:\\[^\r\n]|[^ \t\r\n;&|<>()$`\\])*)", _I | _M, "mask"),
)
_COOKIE_PAIR = rf"{_COOKIE_NAME}=(?:\"[^\"\r\n]*\"|(?:[^\s;\\\"'`]|'(?![\s'\"`;&|<>()]|$))*)"
_COOKIE_INLINE = (rf"\b(?P<set>Set-)?Cookie:[ \t]*(?P<val>{_COOKIE_PAIR}(?:;[ \t]*{_COOKIE_PAIR})*"
                  r"|(?(set)[^\s\\\"';&|<>()$`*=]{16,}+(?![^\s;])|(?!)))")


def _curl_continuation(text: str, pos: int) -> bool:
    ls = text.rfind("\n", 0, pos) + 1
    if not ls:
        return False
    previous = text[text.rfind("\n", 0, ls - 1) + 1:ls - 1].rstrip("\r")
    return previous.rstrip().endswith("\\") and bool(
        rx(r"(?:^|[ \t])(?:-H|--header)(?:[ \t]+|=).*\\[ \t]*$", _I).search(previous))


def headers(text: str) -> Iterator[Hit]:
    low = text.lower()
    if "uthorization" in low:
        for m in rx(_AUTH_HEADER, _I).finditer(text):
            val = m.group("val")
            if not (is_reference_value(val) or (val.startswith("$(") and reference_at(text, m.start("val")))):
                yield Hit.at(m.span("val"), PARTIAL)
    if not (":" in text and ("ookie" in low or any(n in low for n in SECRET_HEADER_NAME_LIST))):
        return
    for pattern, flags, kind in _HEADER_RULES:
        for m in rx(pattern, flags).finditer(text):
            val, s = m.group("val"), m.start("val")
            if kind == "line" and (_curl_continuation(text, m.start()) or starts_with_mask(val)):
                continue
            if kind == "inline" and (rx(r"(?:-H|--header)(?:[ \t]*|=)[\"']?$", _I).search(text, max(0, m.start() - 32), m.start())
                                     or reference_at(text, s)):
                continue
            if kind != "mask" and (is_reference_value(val) or is_mask(val)):
                continue
            yield Hit(s, m.end("val"), FULL, "***")
    if "ookie" in low:
        for m in rx(_COOKIE_INLINE, _I).finditer(text):
            if not is_mask(m.group("val")):
                yield Hit.at(m.span("val"), FULL, "***")


# --- keyword/value connection strings ---------------------------------------------------------------

_KV_BOUNDARY = r"(?<![^\s;\"'])"
_KV_KEYS = (r"host|server|data\s+source|address|addr|network\s+address|user\s*id|uid|"
            r"user(?:name)?|database|dbname|hostaddr|initial\s+catalog|port")
_KV_PW = _KV_BOUNDARY + r"(?:password|pwd)[ \t]*=[ \t]*"
_KV_COMPANION = _KV_BOUNDARY + r"(?:" + _KV_KEYS + r")[ \t]*="
_KV_SEMICOLON = (r";[ \t]*(?:" + _KV_KEYS + r"|password|pwd|driver|encrypt|pooling|integrated\s+security"
                 r"|trusted_connection|trustservercertificate|sslmode|ssl\s+mode|timeout|connect(?:ion)?\s+timeout"
                 r"|application\s+name|search\s+path)[ \t]*=")
_FORMAT_SLOT = r"\{\s*+(?:[A-Za-z0-9_](?:[^;{}@$&#!]|![rsa](?=\s*+[:}]))*+)?\}"
_WRAPPER_CLOSE = frozenset(" \t\r\n,;)]}>/.+&|")


def _kv_value_end(line: str, i: int, semicolon: bool) -> int:
    n = len(line)
    if i >= n:
        return i
    c = line[i]
    if semicolon and c in "{\"'":  # ODBC braces / ADO.NET quotes, doubled closer escapes
        close = "}" if c == "{" else c
        j = i + 1
        while j < n:
            if line[j] == close:
                if j + 1 < n and line[j + 1] == close:
                    j += 2
                    continue
                return j + 1
            j += 1
        return n
    if not semicolon and c in "\"'":  # libpq quoting, backslash escapes
        j = i + 1
        while j < n:
            if line[j] == "\\":
                j += 2
            elif line[j] == c:
                return j + 1
            else:
                j += 1
        return n
    j = i
    stops = ";\r\n" if semicolon else " \t\r\n"
    while j < n and line[j] not in stops and not (line[j] in "\"'" and (j + 1 >= n or line[j + 1] in _WRAPPER_CLOSE)):
        j += 2 if (not semicolon and line[j] == "\\") else 1
    j = min(j, n)
    while semicolon and j > i and line[j - 1] in " \t":
        j -= 1
    return j


def kv_connection_strings(text: str, *, code: bool) -> Iterator[Hit]:
    """``Host=db;Password=…`` (ADO.NET/ODBC/JDBC) and libpq ``host=db password=…`` on one line."""
    if not rx(r"(?:password|pwd)\s*=", _I).search(text):
        return
    for lm in rx(r"[^\n]*\n?").finditer(text):
        line, base = lm.group(0), lm.start()
        if not line or not rx(_KV_PW, _I).search(line) or not rx(_KV_COMPANION, _I).search(line):
            continue
        semicolon = rx(_KV_SEMICOLON, _I).search(line) is not None
        scanned = 0
        for m in rx(_KV_PW, _I).finditer(line):
            if m.start() < scanned:
                continue
            vstart, vend = m.end(), _kv_value_end(line, m.end(), semicolon)
            value = line[vstart:vend]
            eq = line.rindex("=", m.start(), m.end())
            if not value or (not semicolon and line[m.end() - 1] in " \t" and line[eq - 1] not in " \t"):
                continue  # ``the pwd= flag``: prose
            scanned = vend
            bare = value.strip("\"'")
            if code and bare.startswith(("{", "${")) and bare.endswith("}") and (
                    not semicolon or bare.startswith("${") or rx(_FORMAT_SLOT).fullmatch(bare)) and (
                    not rx(_KV_PW, _I).search(line, vstart, vend)):
                continue  # a template slot
            if value[0] == "{" and semicolon:
                masked = "{***}"
            elif value[0] in "\"'" and len(value) > 1 and value[-1] == value[0]:
                masked = f"{value[0]}***{value[0]}"
            else:
                masked = "***"
            if not is_mask(bare):
                yield Hit(base + vstart, base + vend, FULL, masked)


# --- force-only and whole-text rules ---------------------------------------------------------------

_BASIC_PAIR = (r"(?<![A-Za-z0-9_.\-])(?P<name>[A-Za-z][A-Za-z0-9_.\-]{0,63})=(?P<q>[\"']?)"
               r"(?P<user>[A-Za-z0-9._~\-]{2,})(?::(?!//)(?P<pw>[^\s'\"/:@]+))(?P=q)(?![^\s;,&|)\]}\"'`])")
_HASH_ALGOS = frozenset({"md5", "sha1", "sha224", "sha256", "sha384", "sha512", "sha3-224", "sha3-256", "sha3-384",
                         "sha3-512", "blake2b", "blake2s", "ripemd160", "crc32", "crc32c"})
_SENSITIVE_FORM_PARAMS = frozenset({
    "access_token", "refresh_token", "id_token", "token", "api_key", "apikey", "client_secret", "password",
    "auth", "jwt", "session", "secret", "key", "code", "signature", "x-amz-signature", "x-goog-signature",
    "sig", "usertoken"})


def basic_pairs(text: str) -> Iterator[Hit]:
    """``PROXY_AUTH=user:pass`` under a name that says it holds a login pair."""
    if "=" not in text:
        return
    for m in rx(_BASIC_PAIR).finditer(text):
        pw = m.group("pw")
        if (pw and rx(r"auth|basic|cred|login|proxy|userpass|userinfo", _I).search(m.group("name"))
                and not rx(r"^[vV]?\d+(\.\d+)+").search(pw) and not rx(r"[a-z]++(?:[.\-][a-z]++)*+").fullmatch(pw)
                and len(pw) >= 8 and any(c.isalpha() for c in pw) and m.group("user").lower() not in _HASH_ALGOS
                and not is_mask(pw) and not is_userinfo_placeholder(pw)):
            yield Hit.at(m.span("pw"), FULL, "***")


def form_body(text: str) -> Iterator[Hit]:
    """A whole text that is one ``k=v&k=v`` body: sensitive params by name."""
    stripped = text.strip()
    if "\n" in text or "&" not in text or not rx(
            r"[A-Za-z_][A-Za-z0-9_.-]*=[^&\s]*(?:&[A-Za-z_][A-Za-z0-9_.-]*=[^&\s]*)+").fullmatch(stripped):
        return
    base = text.find(stripped)
    for m in rx(r"(?:^|&)([^=&]*)=([^&]*)").finditer(stripped):
        if m.group(1).lower() in _SENSITIVE_FORM_PARAMS and not is_mask(m.group(2)):
            yield Hit(base + m.start(2), base + m.end(2), FULL, "***")

