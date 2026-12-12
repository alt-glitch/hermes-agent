"""Reference completion follows the authorized workspace and active terminal."""
from pathlib import Path

from tests.integration.test_rpc_settings import Client

from hermes.store.records import MessageRecord, SessionRecord
from hermes.store.sessions import SessionStore, open_state


def test_reference_completions_filter_before_limit_and_rank_only_inside_the_workspace(tmp_path: Path) -> None:
    home, root = tmp_path / "home", tmp_path / "workspace"
    home.mkdir()
    nested = root / "design docs"
    nested.mkdir(parents=True)
    (nested / "appChrome.tsx").touch()
    (root / "appHeader.tsx").touch()
    (root / "chrome.ts").touch()
    (root / "a").mkdir()
    (root / "b").mkdir()
    (root / "node_modules").mkdir()
    (root / "node_modules/otherChrome.ts").touch()
    outsider = tmp_path / "outsider"
    outsider.mkdir()
    (outsider / "secretChrome.ts").touch()
    (root / "elsewhere").symlink_to(outsider, target_is_directory=True)
    (root / "aliasChrome.ts").symlink_to(outsider / "secretChrome.ts")
    secondary = home / "profiles/other"
    secondary.mkdir(parents=True)
    (secondary / "privateChrome.ts").touch()
    store = SessionStore(open_state(home))
    store.create(SessionRecord(id="original", source="desktop", model="m", started_at=1.0, cwd=str(root),
                               profile_name="default", user_id=None, system_prompt="p", tool_surface="[]",
                               billing_provider="custom", billing_base_url="http://x"),
                 MessageRecord(role="user", content="hello", timestamp=1.0))
    store.db.close()
    client = Client(home)

    def rows(prefix: str, kind: str = "any", **args: object) -> list[str]:
        return client.ok("files.complete", {"prefix": prefix, "reference": kind, "cwd": str(root), **args})["items"]

    try:
        assert rows("", "folder", limit=1) == ["a/"]
        assert rows("", "file", limit=1) == ["appHeader.tsx"]
        assert rows("chrome") == ["chrome.ts", "design docs/appChrome.tsx"]
        assert rows("achrm", "file") == ["design docs/appChrome.tsx"]
        assert rows("design docs/app") == ["design docs/appChrome.tsx"]
        assert rows("chrome", session="original", cwd=str(outsider)) == rows("chrome")
        assert rows("chrome", session="missing") == []
        assert rows("chrome", cwd=str(secondary)) == []
        assert rows("chrome", cwd=str(home)) == []
        for prefix in ("../outsider/", "elsewhere/", f"{outsider}/", "//smb/share/", r"\\server\share\\"):
            assert rows(prefix) == []
        assert rows("chrome", cwd=str(outsider)) == ["secretChrome.ts"]
        assert rows("chrome", session="original") == ["chrome.ts", "design docs/appChrome.tsx"]
        (root / "chrome-note.md").touch()
        assert "chrome-note.md" in rows("chrome")
        (home / "config.yaml").write_text("terminal:\n  backend: ssh\n")
        assert rows("chrome") == []
        (home / "config.yaml").write_text("terminal:\n  backend: local\n")
        assert "chrome.ts" in rows("chrome")
    finally:
        client.close()
