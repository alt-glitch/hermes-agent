"""A stand-in for the person's `$EDITOR` in `test_cli_journey_vs_main.py`: `journey_editor.py MODE FILE` changes
FILE as MODE says and exits 0."""

import sys
from pathlib import Path

mode, path = sys.argv[1], Path(sys.argv[2])
text = path.read_text(encoding="utf-8")
if mode == "append":
    path.write_text(text.rstrip("\n") + "\nAdded in the editor.\n", encoding="utf-8")
elif mode == "bom":
    path.write_bytes("﻿".encode() + b"Rewritten with a byte order mark\n")
elif mode == "empty":
    path.write_text("", encoding="utf-8")
elif mode == "plain":
    path.write_text("No frontmatter at all.\n", encoding="utf-8")
elif mode != "same":
    raise SystemExit(f"unknown mode {mode}")
