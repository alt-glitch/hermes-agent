"""Dangerous-command detection: which shell commands are refused outright or need consent.

- `lexer`: bash command lines to simple commands (words quote-removed, `$'..'` decoded,
  brace-expanded, heredocs, substitutions), in one linear pass.
- `expansion`: ANSI-C `$'..'` decoding and brace expansion.
- `rules.launch`: the launcher table (`sudo`, `timeout`, `env -S`, `xargs` ...) and carrier payloads.
- `view`: every program a command line runs, launchers peeled and carried code re-read.
- `paths`: the path classes rules ask about (system roots, credentials, Hermes stores).
- `matchers`: shared matchers over tokens, streams and programs.
- `rules.floor`: the hardline rules; `rules.words`, `rules.windows`, `rules.programs`, `rules.hermes_ops`, `rules.exec`: the prompt rules.
- `table`: the rule rows in `main`'s order, keyed by `main`'s pattern descriptions.
- `scanner`: `scan`, `commands`, `sudo_reads_stdin`, `canonical_key`; `aliases.json`: legacy allowlist spellings.
"""

from hermes.tools.approval.detect.scanner import (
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
