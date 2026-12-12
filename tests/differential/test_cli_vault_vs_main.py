"""`hermes vault` (bare: the list), `hermes vault list`, `hermes vault add`, `hermes vault rm`, `hermes vault sources`,
`hermes vault key` and `hermes vault key migrate` against `main`: the same steps on two homes, the answers to `add`
piped in (a login with an authenticator key, a card, an address, refusals), stdout, stderr and the exit code equal at
every step (each side's minted handles and the scratch path masked), then each vault decrypted with its own key and
compared as data (times and ids aside), and `config.yaml` byte for byte. Needs `HERMES_MAIN`.
"""

import json
import re
import subprocess
import sys
from pathlib import Path

from main_tree import hermes as main_hermes
from main_tree import launcher, requires_main

pytestmark = requires_main

NEW = Path(sys.executable).with_name("hermes")
HANDLE = re.compile(r"vault_[0-9a-f]{12}")


def _run(side: str, root: Path, argv: list[str], answers: str = "") -> tuple[int, str, str]:
    home = root / "home"
    env = {"PATH": "/usr/bin:/bin", "HOME": str(root / "user"), "TZ": "UTC", "NO_COLOR": "1", "COLUMNS": "100"}
    if side == "main":
        command = [str(launcher()), str(main_hermes()), *argv]
        env.update(BENCH_HOME=str(home), BENCH_CWD=str(root))
    else:
        command = [str(NEW), *argv]
        env.update(HERMES_HOME=str(home))
    done = subprocess.run(command, capture_output=True, text=True, env=env, cwd=root, input=answers, timeout=120)
    return done.returncode, done.stdout, done.stderr


def _masked(text: str, root: Path, minted: dict[str, str]) -> str:
    return HANDLE.sub(lambda m: minted.setdefault(m[0], f"<h{len(minted)}>"), text.replace(str(root), "ROOT"))


def _vault(root: Path, minted: dict[str, str]) -> list[str]:
    from cryptography.fernet import Fernet

    base = root / "home" / "vault"
    if not (base / "vault.json.enc").exists():
        return []
    data = json.loads(Fernet((base / "vault.key").read_bytes().strip()).decrypt((base / "vault.json.enc").read_bytes()))
    items = []
    for item in data["items"]:
        item.pop("created_at", None)
        items.append(_masked(json.dumps(item, sort_keys=True), root, minted))
    return sorted(items)


LOGIN = "login\nGitHub work\nhttps://github.com/settings\nusername\nme-the-dev\nhunter2\nJBSWY3DPEHPK3PXP\n"
CARD = "Visa\nhttps://shop.example.com\n4111111111111111\nAda\n12\n2030\n123\n\n"
ADDRESS = "Home\nhttps://shop.example.com\n1 Main St\n\nSpringfield\n\n12345\nUS\n"

STEPS: tuple[tuple[list[str], str], ...] = (
    (["vault"], ""),
    (["vault", "list"], ""),
    (["vault", "key"], ""),
    (["vault", "sources"], ""),
    (["vault", "add"], LOGIN),
    (["vault", "add", "--kind", "payment"], CARD),
    (["vault", "add", "--kind", "address"], ADDRESS),
    (["vault", "add"], "bogus\nlogin\nBad\nnot-a-url\nemail\na@b.c\npw\n\n"),
    (["vault", "list"], ""),
    (["vault", "key"], ""),
    (["vault", "sources", "--disable", "bitwarden"], ""),
    (["vault", "sources"], ""),
    (["vault", "sources", "--enable", "nope"], ""),
    (["vault", "sources", "--enable", "bitwarden"], ""),
    (["vault", "key", "migrate", "--to", "file"], ""),
    (["vault", "rm", "vault_000000000000"], ""),
)


def test_vault_as_main(tmp_path: Path) -> None:
    # Rich wraps long paths before we mask them. Equal-width homes compare the exact same terminal layout.
    roots = {"main": tmp_path / "main", "new": tmp_path / "ours"}
    for root in roots.values():
        for part in ("home", "user"):
            (root / part).mkdir(parents=True)
    minted: dict[str, dict[str, str]] = {side: {} for side in roots}
    differences = []

    def step(argv: list[str], answers: str) -> dict[str, tuple[str, ...]]:
        got = {side: _run(side, root, argv, answers) for side, root in roots.items()}
        shown = {side: tuple(_masked(str(x), roots[side], minted[side]) for x in got[side]) for side in roots}
        if shown["main"] != shown["new"]:
            differences.append((argv, shown["main"], shown["new"]))
        return {side: got[side][1:] for side in roots}

    for argv, answers in STEPS:
        step(argv, answers)
    first = {side: HANDLE.findall(_run(side, root, ["vault", "list"])[1])[0] for side, root in roots.items()}
    for side, root in roots.items():  # each side removes its own first item
        got = _run(side, root, ["vault", "rm", first[side]])
        minted[side].setdefault(first[side], "<rm>")
        assert got[0] == 0
    step(["vault", "list"], "")
    assert not differences, json.dumps(differences, indent=1, ensure_ascii=False)[:8000]
    assert _vault(roots["new"], minted["new"]) == _vault(roots["main"], minted["main"])
    files = {side: (root / "home" / "config.yaml").read_bytes() for side, root in roots.items()}
    assert files["new"] == files["main"]
