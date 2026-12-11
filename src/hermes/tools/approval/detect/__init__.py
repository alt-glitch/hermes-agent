"""Dangerous-command detection: which shell commands are refused outright or need consent.

- `_lex`: bash command lines to simple commands (words quote-removed, `$'..'` decoded,
  brace-expanded, heredocs, substitutions), in one linear pass.
- `_words`: ANSI-C `$'..'` decoding and brace expansion.
- `_launch`: the launcher table (`sudo`, `timeout`, `env -S`, `xargs` ...) and carrier payloads.
- `_view`: every program a command line runs, launchers peeled and carried code re-read.
- `_paths`: the path classes rules ask about (system roots, credentials, Hermes stores).
- `_match`: shared matchers over tokens, streams and programs.
- `_floor`: the hardline rules; `_text`, `_windows`, `_tools`, `_ops`, `_exec`: the prompt rules.
- `_table`: the rule rows in `main`'s order, keyed by `main`'s pattern descriptions.
- `_scan`: `scan`, `commands`, `sudo_reads_stdin`, `canonical_key`; `aliases.json`: legacy allowlist spellings.
"""

from hermes.tools.approval.detect._scan import (
    Context,
    Finding,
    Scan,
    canonical_key,
    canonical_keys,
    commands,
    scan,
    sudo_reads_stdin,
)

__all__ = ["Context", "Finding", "Scan", "canonical_key", "canonical_keys", "commands", "scan", "sudo_reads_stdin"]
