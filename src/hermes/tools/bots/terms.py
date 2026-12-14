"""The words Bot Mode's parts share: the mention forms a friendly name answers to, and the closed reason codes a
failed delivery carries (main's `bots/roster_probe.local_alias_map` forms and `bots/failure_reasons.py`)."""

import re

RESERVED_ALIASES = frozenset({"all", "everyone", "user", "default", "hermes"})


def alias_forms(value: str) -> set[str]:
    """Lower-cased mention forms of a friendly name, as the Desktop's mention parser makes them: slugified
    (`"Dr. Foo"` -> `dr-foo`) and collapsed (`drfoo`); reserved tokens and empty forms dropped."""
    name = str(value or "").strip().lower()
    slug = re.sub(r"[^a-z0-9_-]+", "-", name).strip("-")
    collapsed = re.sub(r"[^a-z0-9_-]+", "", name)
    return {f for f in (slug, collapsed)
            if f and re.fullmatch(r"[a-z0-9][a-z0-9_-]*", f) and f not in RESERVED_ALIASES}


_STATUS = r"(?:error code:?\s*|status(?:\s*code)?:?\s*|http\s*)"
_REASONS: tuple[tuple[re.Pattern[str], str], ...] = tuple((re.compile(p, re.IGNORECASE), code) for p, code in (
    (r"could not read this profile's [^(]+\(an internal profile-scoping bug"
     r"|served_profile_child_env\(inherit_credentials=true\)", "target_scope_unresolved"),
    (rf"authentication_error|invalid api key|{_STATUS}(?:401|403)\b", "provider_auth_or_access"),
    (rf"{_STATUS}402\b|out of funds|quota|balance", "provider_quota_limit"),
    (rf"{_STATUS}429\b|rate.?limit", "provider_rate_limit"),
    (rf"{_STATUS}5\d{{2}}\b|server[ _]?error|overloaded", "provider_server_error"),
    (r"context length|context_overflow|maximum context", "context_overflow"),
    (r"no llm provider configured|missing config|no access token", "missing_config"),
    (r"model .*(not found|does not exist)|model_not_found", "model_unavailable")))


def reason(text: str) -> str:
    """The closed reason code for an error text (`unknown` when nothing matches): main's classify_agent_error."""
    return next((code for pattern, code in _REASONS if text.strip() and pattern.search(text)), "unknown")
