"""The home as setup reads it: `config.yaml` and `.env` parsed once into a frozen `Current`.

This is the one parse of the files for setup; flows read the fields, never the raw tree. A file that
cannot be read raises `hermes.core.config.store.Unreadable` here, before any question is asked.
"""

from collections.abc import Mapping
from dataclasses import dataclass

from hermes.core.config.store import ConfigStore


@dataclass(frozen=True, slots=True)
class Current:
    exists: bool  # config.yaml is on disk
    model: str  # model.default (or a bare `model: name`)
    provider: str  # model.provider, lowercased
    base_url: str
    api_mode: str  # model.api_mode, "" when unset
    effort: str  # agent.reasoning_effort as a tier word ("none" when disabled), "" when unset
    terminal: str  # terminal.backend, "local" when unset
    tts: str
    edge_voice: str
    stt: str
    stt_models: Mapping[str, str]
    max_turns: str  # agent.max_turns as `main` shows it: "None" when unset (unlimited, main's c32119b12c)
    tool_progress: str  # display.tool_progress, "" when unset
    compression: float  # compression.threshold, 0.5 when unset
    sharing: bool  # telemetry.shared_metrics.enabled and .send both true
    offered: bool  # the shared-metrics offer was answered (telemetry.shared_metrics.offer_version set)
    env: Mapping[str, str]  # .env as written (unexpanded)
    environ: Mapping[str, str]  # the launch environment

    def value(self, name: str) -> str:
        """A variable from `.env`, else the launch environment."""
        return self.env.get(name) or self.environ.get(name, "") or ""


def _section(tree: Mapping[str, object], name: str) -> Mapping[str, object]:
    value = tree.get(name)
    return value if isinstance(value, dict) else {}


def _text(value: object) -> str:
    return "" if value is None or isinstance(value, (dict, list)) else str(value).strip()


def _effort(value: object) -> str:
    if isinstance(value, dict):
        if value.get("enabled") is False:
            return "none"
        value = value.get("effort")
    if value is False:
        return "none"
    return _text(value).lower()


def _float(value: object, default: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return default
    try:
        return float(value)
    except ValueError:
        return default


def read(store: ConfigStore, environ: Mapping[str, str]) -> Current:
    tree = store.user()
    raw_model = tree.get("model")
    model = _section(tree, "model")
    agent = _section(tree, "agent")
    shared = _section(_section(tree, "telemetry"), "shared_metrics")
    tts, stt = _section(tree, "tts"), _section(tree, "stt")
    max_turns = agent.get("max_turns", tree.get("max_turns"))
    return Current(
        exists=store.config_path.exists(),
        model=_text(model.get("default")) if model else _text(raw_model),
        provider=_text(model.get("provider")).lower(),
        base_url=_text(model.get("base_url")),
        api_mode=_text(model.get("api_mode")).lower(),
        effort=_effort(agent.get("reasoning_effort")),
        terminal=_text(_section(tree, "terminal").get("backend")) or "local",
        tts=_text(tts.get("provider")) or "edge",
        edge_voice=_text(_section(tts, "edge").get("voice")) or "en-US-AriaNeural",
        stt=_text(stt.get("provider")) or "local",
        stt_models={key: _text(row.get("model_id" if key == "elevenlabs" else "model"))
                    for key, row in stt.items() if isinstance(row, dict)},
        max_turns=str(max_turns),
        tool_progress=_text(_section(tree, "display").get("tool_progress")),
        compression=_float(_section(tree, "compression").get("threshold"), 0.5),
        sharing=shared.get("enabled") is True and shared.get("send") is True,
        offered="offer_version" in shared,
        env=store.env().raw,
        environ=environ,
    )
