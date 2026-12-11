"""Read and write every real `auth.json` under --fixtures through `AuthStore` and check nothing is lost.

    .venv/bin/python scripts/model/auth_roundtrip.py --fixtures DIR --scratch DIR

Each file is copied to --scratch first (the fixtures are read-only and private) and given `main`'s
own bytes (the redacted copies end in a newline `main` never writes). Per file:
  read      `AuthStore.read()` and a change that changes nothing leave the bytes as they were;
  lossless  the snapshot holds every key path of the file, in the file's order;
  change    one change (a new top-level key) gives exactly the bytes `main`'s load-change-save gives,
            and every other key path keeps its value and order.
The report names files by home and profile and prints a hash of the key structure (key paths and
value types, never values), so two runs can be compared without anything private leaving the host.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
import sys
from pathlib import Path
from typing import Any

NOW = 1_800_000_000.0


def structure(value: Any, path: str = "") -> list[str]:
    if isinstance(value, dict):
        out = [f"{path}{{}}"]
        for key, inner in value.items():
            out += structure(inner, f"{path}/{key}")
        return out
    if isinstance(value, list):
        out = [f"{path}[{len(value)}]"]
        for index, inner in enumerate(value):
            out += structure(inner, f"{path}/{index}")
        return out
    return [f"{path}:{type(value).__name__}"]


def thaw(value: Any) -> Any:
    from collections.abc import Mapping

    if isinstance(value, Mapping):
        return {k: thaw(v) for k, v in value.items()}
    if isinstance(value, tuple):
        return [thaw(v) for v in value]
    return value


def main_save(text: str, change: Any) -> str:
    from datetime import UTC, datetime

    raw = json.loads(text)
    raw.setdefault("providers", {})
    change(raw)
    raw["version"] = 1
    raw["updated_at"] = datetime.fromtimestamp(NOW, UTC).isoformat()
    return json.dumps(raw, indent=2, ensure_ascii=False)


def check(source: Path, scratch: Path) -> dict[str, Any]:
    from hermes.model.credentials import AuthStore

    home = scratch / "home"
    shutil.rmtree(home, ignore_errors=True)
    home.mkdir(parents=True)
    parsed = json.loads(source.read_text(encoding="utf-8"))
    text = json.dumps(parsed, indent=2, ensure_ascii=False)
    path = home / "auth.json"
    path.write_text(text, encoding="utf-8")
    store = AuthStore(path)
    snapshot = store.read()
    store.transact(lambda document: None, now=NOW)
    unchanged = path.read_text(encoding="utf-8") == text
    lossless = structure(thaw(snapshot.data)) == structure(parsed)

    def probe(document: dict[str, Any]) -> None:
        document["_roundtrip_probe"] = True

    store.transact(probe, now=NOW)
    written = path.read_text(encoding="utf-8")
    after = json.loads(written)
    after.pop("_roundtrip_probe")
    kept = {k: v for k, v in after.items() if k != "updated_at"} == {
        k: v for k, v in parsed.items() if k != "updated_at"
    }
    return {
        "read_unchanged": unchanged,
        "lossless": lossless,
        "change_as_main": written == main_save(text, probe),
        "others_kept": kept and structure(after) == structure(parsed),
        "structure": hashlib.sha256("\n".join(structure(parsed)).encode()).hexdigest()[:16],
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fixtures", type=Path, required=True)
    parser.add_argument("--scratch", type=Path, required=True)
    args = parser.parse_args()
    failures = 0
    files = sorted(p for p in args.fixtures.rglob("auth.json") if not p.name.startswith("._"))
    for index, source in enumerate(files):
        result = check(source, args.scratch / str(index))
        name = source.relative_to(args.fixtures).parent.as_posix() or "."
        ok = all(v for k, v in result.items() if k != "structure")
        failures += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {name:40} " + " ".join(f"{k}={v}" for k, v in result.items()))
    print(f"{len(files) - failures} of {len(files)} files round-trip as main writes them")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
