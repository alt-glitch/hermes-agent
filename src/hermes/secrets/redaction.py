"""Which values a secret source applied are masked, by exact substring, in every tool result of the profile.

As `main`'s agent/redact_secret_sources.py: the shape passes cannot recognise an arbitrary vault value (a
`DATABASE_URL`, an opaque field with no vendor prefix), so each value a source applied is masked wherever a tool
result shows it, whatever `security.redact_secrets` says (a vault value is a hard model-egress boundary). A bulk
source also supplies ordinary settings (`AWS_REGION=eu-central-1`, `PROJECT_DIR=/srv/app`) whose every occurrence
would then be masked, so a value counts only when its variable is secret-named (but not a plain word or a lowercase
host under such a name, except for a password), it has a credential shape the redactor masks anyway, or it spans
lines (keys, certificates, service-account JSON). Values under 8 characters never count.
"""

import json
import re
from collections.abc import Mapping

from hermes.core.redact import Mode, Redactor, key_has_secret_keyword
from hermes.core.redact.vocab import has_password_keyword, is_glued_credential_env

MARK = "«redacted:secret-source»"
type SecretPairs = tuple[tuple[str, str], ...]   # (spelling, placeholder), longest spelling first
_MIN_CHARS = 8
_PLAIN_WORD_OR_HOST = re.compile(r"[A-Za-z][a-z]*|[a-z0-9-]+(?:\.[a-z0-9-]+)+")
_PEM_ARMOR = "-----BEGIN "
_SECRET_LINE = re.compile(r"[A-Za-z0-9+/=]{16,}")   # a PEM (64) or OpenSSH (70) body line, or the last short one


def _counts(name: str, value: str) -> bool:
    stripped = value.strip()
    if len(stripped) < _MIN_CHARS:
        return False
    if "\n" in stripped or str(Redactor().redact(stripped, Mode(force=True))) != stripped:
        return True
    if has_password_keyword(name) or is_glued_credential_env(name):   # PGPASSWORD, MYSQL_PWD, SSHPASS
        return True
    return key_has_secret_keyword(name) and not _PLAIN_WORD_OR_HOST.fullmatch(stripped)


def _pem_texts(value: str) -> list[str]:
    """Every PEM-bearing text in *value*: itself, and each string inside it when it is JSON (a service account's
    `private_key` carries its key as `\\n`-escaped text)."""
    if _PEM_ARMOR not in value:
        return []
    texts = [value]
    if "\\n" not in value:
        return texts
    try:
        stack: list[object] = [json.loads(value)]
    except ValueError:
        stack = [value.replace("\\n", "\n")]
    while stack:
        item = stack.pop()
        if isinstance(item, dict):
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
        elif isinstance(item, str) and _PEM_ARMOR in item:
            texts.append(item)
            if "\\n" in item:   # a store that kept literal \n inside the decoded string
                texts.append(item.replace("\\r\\n", "\n").replace("\\n", "\n"))
    return texts


def _fragments(value: str) -> list[str]:
    """The joined form (what `tr -d '\\n'` leaves) and, for a PEM value, each body line: line-oriented output
    (`sed -n 2,4p key.pem`) leaves only the line to recognise."""
    out: list[str] = []
    if "\n" in value or "\r" in value:
        joined = value.replace("\r", "").replace("\n", "")
        if len(joined) >= _MIN_CHARS * 2:   # `us\neu` -> `useu` would mask ordinary words
            out.append(joined)
    for text in _pem_texts(value):
        out.extend(line for line in (raw.strip() for raw in text.splitlines()) if _SECRET_LINE.fullmatch(line))
    return out


def exact_secrets(applied: Mapping[str, str]) -> SecretPairs:
    """(spelling, placeholder) pairs for the values *applied* (name -> value, what the sources set) that count,
    longest first: each value, stripped, JSON-escaped both ways, and its multi-line fragments."""
    forms: dict[str, None] = {}
    for name, value in applied.items():
        if not _counts(name, value):
            continue
        forms.update(dict.fromkeys((value, value.strip(), json.dumps(value)[1:-1],
                                    json.dumps(value, ensure_ascii=False)[1:-1], *_fragments(value))))
    return tuple((form, MARK) for form in sorted(forms, key=len, reverse=True) if form)
