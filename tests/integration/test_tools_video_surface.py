"""The agent can find and invoke the five media/search tools without a network during discovery."""

import json
from pathlib import Path

from hermes.core.config.store import ConfigStore
from hermes.core.home import Home
from hermes.model import ToolCall
from hermes.tools import ConversationState, SurfaceContext, ToolContext, build_surface, run_tool
from hermes.tools.media.vision import source
from hermes.tools.web import WebSettings, xai

MEDIA = {"video_analyze", "video_generate", "xai_video_edit", "xai_video_extend", "x_search"}


def _session(home: Path, **env: str):
    env = {"HERMES_HOME": str(home), **env}
    (home / "config.yaml").write_text("""video_gen:
  provider: xai
model:
  provider: custom
  base_url: http://127.0.0.1:1/v1
tools:
  tool_search:
    enabled: false
""")
    config = ConfigStore(home).load(lookup=env.get)
    surface = build_surface(SurfaceContext("cli", "scripted", "custom", True, config, env,
                                           enabled_toolsets=("video", "video_gen", "x_search")))
    ctx = ToolContext(home=Home.at(home), cwd=home, environ=env, config=config, session_id="s",
                      platform="cli", state=ConversationState())
    return surface, ctx


def test_toolset_gates_and_invocation(tmp_path: Path) -> None:
    surface, _ = _session(tmp_path)
    assert surface.names & MEDIA == {"video_analyze"}
    surface, ctx = _session(tmp_path, XAI_API_KEY="mock-api-key")
    assert surface.names & MEDIA == MEDIA
    for tool, args, message in (
        ("video_analyze", {"video_url": "absent.mp4", "question": "why?"}, "Invalid video source"),
        ("video_generate", {"prompt": "p", "operation": "extend"}, "only supports"),
        ("xai_video_edit", {"prompt": "p", "video_url": "local.mp4"}, "public HTTPS"),
        ("xai_video_extend", {"prompt": "p", "video_url": "local.mp4"}, "public HTTPS"),
        ("x_search", {"query": "p", "from_date": "bad"}, "must be YYYY-MM-DD"),
    ):
        result = run_tool(ToolCall("call", tool, json.dumps(args)), surface, ctx).outcome
        assert message in json.loads(result.content)["error"]


def test_profile_login_and_metered_key_selection(tmp_path: Path) -> None:
    login = {"providers": {"xai-oauth": {"tokens": {"access_token": "fake-oauth", "refresh_token": "fake-r"}}}}
    (tmp_path / "auth.json").write_text(json.dumps(login))
    profile = tmp_path / "profiles" / "work"
    profile.mkdir(parents=True)
    surface, ctx = _session(profile)
    assert surface.names & MEDIA == MEDIA
    assert xai.metered_credentials(WebSettings.read(ctx)) == ("fake-oauth", "https://api.x.ai/v1", "xai-oauth")
    assert not (profile / "auth.json").exists()
    _, ctx = _session(profile, XAI_API_KEY="paid", HERMES_XAI_BASE_URL="https://api.x.ai.example/other")
    settings = WebSettings.read(ctx)
    assert xai.metered_credentials(settings) == ("paid", "https://api.x.ai/v1", "xai")
    assert xai.credentials(settings) == ("fake-oauth", "https://api.x.ai/v1")
    (profile / "auth.json").write_text(json.dumps({"suppressed_sources": {"xai": ["env:XAI_API_KEY"]}}))
    assert xai.metered_credentials(settings) == ("fake-oauth", "https://api.x.ai/v1", "xai-oauth")


def test_invisible_retry_is_unambiguous_and_checks_resolved_symlink(tmp_path: Path) -> None:
    surface, ctx = _session(tmp_path)
    absent = tmp_path / "clip 1.mov"
    alternate = tmp_path / "clip\u202f1.mov"
    (tmp_path / ".env").write_text("env content")
    alternate.symlink_to(tmp_path / ".env")
    call = ToolCall("call", "video_analyze", '{"video_url":"clip 1.mov","question":"q"}')
    result = run_tool(call, surface, ctx).outcome
    assert "Access denied" in json.loads(result.content)["error"]
    (tmp_path / "clip\u00a01.mov").write_bytes(b"second")
    assert source.on_disk(absent) == absent
