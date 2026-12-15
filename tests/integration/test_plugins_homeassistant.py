"""The Home Assistant plugin (`plugins/homeassistant`, plugin API 1) against a local stand-in for Home Assistant
(`homeassistant_standin.py`), with `tests/e2e/fake_provider.py` as the model.

What a user lives through: the plugin installs into a fresh home with the real `hermes plugins install`,
validates and passes the doctor; the model calls its four tools through `hermes -z` and reads the same
results and refusals the previous plugin gave (the operator allow/deny lists set by the old `HASS_*`
variables and by the plugin's settings); the gateway builds its platform the way it builds any plugin
platform, and a state change in Home Assistant reaches the agent as an event while a reply becomes a
persistent notification titled "Hermes Agent"; a real `hermes gateway run` does the whole round trip.
"""

import asyncio
import importlib.util
import json
import os
import subprocess
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parent))
from homeassistant_standin import StandIn

REPO = Path(__file__).resolve().parents[2]
PLUGIN = REPO / "plugins" / "homeassistant"
HERMES = str(Path(sys.executable).parent / "hermes")
TOKEN = "ha-test-token"
_spec = importlib.util.spec_from_file_location("fake_provider_ha", REPO / "tests" / "e2e" / "fake_provider.py")
assert _spec is not None and _spec.loader is not None
fake_provider = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(fake_provider)
pytestmark = pytest.mark.platforms("posix")


def environ(home: Path) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith(("HERMES_", "HASS_", "HOMEASSISTANT_"))}
    env.update(HERMES_HOME=str(home), TZ="UTC", NO_COLOR="1", COLUMNS="120")
    return env


def hermes(home: Path, *args: str, timeout: float = 120) -> subprocess.CompletedProcess[str]:
    return subprocess.run([HERMES, *args], cwd=home.parent, env=environ(home), stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, timeout=timeout, check=False)


@pytest.fixture
def standin() -> Iterator[StandIn]:
    found = StandIn(TOKEN)
    yield found
    found.close()


@pytest.fixture
def home(tmp_path: Path) -> Path:
    """A fresh home with the plugin installed and enabled by the real command."""
    found = tmp_path / "home"
    found.mkdir()
    installed = hermes(found, "plugins", "install", str(PLUGIN), "--enable")
    assert installed.returncode == 0, installed.stdout + installed.stderr
    return found


def write_home(home: Path, *, env: dict[str, str], config: str = "", model_port: int | None = None) -> None:
    model = (f"model:\n  provider: custom\n  default: fake-model\n  base_url: http://127.0.0.1:{model_port}/v1\n"
             if model_port else "")
    path = home / "config.yaml"
    path.write_text((path.read_text() if path.exists() else "") + model + config)
    (home / ".env").write_text("OPENAI_API_KEY=sk-fake\n" + "".join(f"{k}={v}\n" for k, v in env.items()))


def ask(home: Path, log: Path, steps: list[dict[str, Any]], *, env: dict[str, str],
        config: str = "") -> list[dict[str, Any]]:
    """`hermes -z` with the scripted model; the request bodies the model received."""
    server = fake_provider.serve(steps, log)
    try:
        write_home(home, env=env, config=config, model_port=server.server_address[1])
        proc = hermes(home, "-z", "Look after the house.")
    finally:
        server.shutdown()
        server.server_close()
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert proc.stdout == "Done.\n"
    return [json.loads(line)["body"] for line in log.read_text().splitlines() if line]


def tool_results(bodies: list[dict[str, Any]]) -> list[Any]:
    """Every tool result the model read, decoded, in the order the calls were made. A tool-loop note the agent adds
    after a result (a tool failing again; the agent's guard, not the plugin's) is checked apart: it is main's
    same-tool warning, on a call of a tool that already failed twice this turn."""
    last = bodies[-1]["messages"]
    calls = [c["id"] for m in last if m["role"] == "assistant" for c in m.get("tool_calls") or ()]
    rows = {m["tool_call_id"]: m["content"] for m in last if m["role"] == "tool"}
    decoded = []
    for call in calls:
        value, end = json.JSONDecoder().raw_decode(rows[call])
        note = rows[call][end:].strip()
        assert not note or note.startswith("[Tool loop warning: same_tool_failure_warning; count="), note
        decoded.append(value)
    return decoded


def calls(*pairs: tuple[str, dict[str, Any]]) -> dict[str, Any]:
    return {"tool_calls": [{"name": name, "arguments": args} for name, args in pairs]}


GUIDE = ("Call ha_call_service with explicit entity_id values that the operator allow/deny lists permit, or ask "
         "the operator to adjust the lists.")


def test_installs_validates_and_passes_the_doctor(home: Path) -> None:
    validated = hermes(home, "plugins", "validate", str(PLUGIN))
    assert validated.returncode == 0 and validated.stdout.endswith("Validation passed.\n"), validated.stdout
    doctor = hermes(home, "plugins", "doctor", "homeassistant", "--ci")
    assert doctor.returncode == 0, doctor.stdout + doctor.stderr
    assert "OK:" in doctor.stdout and "4 tools, 1 platforms" in doctor.stdout
    assert hermes(home, "plugins", "list", "--plain").stdout.startswith("enabled ")
    shown = hermes(home, "plugins", "config", "homeassistant").stdout
    assert "url (string)" in shown and "[env HASS_URL]" in shown and "secret HASS_TOKEN" in shown


def test_the_tools_are_offered_only_with_a_token(home: Path) -> None:
    from hermes.core.home import Home
    from hermes.plugins import Plugins
    from hermes.plugins.bindings.tools import tool_specs

    for env, offered in (({}, False), ({"HASS_TOKEN": TOKEN}, True)):
        specs, clashes = tool_specs(Plugins.open(Home.at(home), env))
        assert clashes == [] and {s.toolset for s in specs} == {"homeassistant"}
        assert [(s.name, s.available(None) if callable(s.available) else None) for s in specs] == [
            (name, offered) for name in ("ha_list_entities", "ha_get_state", "ha_list_services", "ha_call_service")]


def test_the_model_reads_and_controls_the_house(home: Path, standin: StandIn, tmp_path: Path) -> None:
    steps = [
        calls(("ha_list_entities", {"domain": "light"}),
              ("ha_list_entities", {"area": "kitchen"}),
              ("ha_get_state", {"entity_id": "automation.morning"}),
              ("ha_get_state", {"entity_id": "light.nope"}),
              ("ha_list_services", {"domain": "light"})),
        calls(("ha_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.kitchen",
                                   "data": {"brightness": 200}}),
              ("ha_call_service", {"domain": "light", "service": "turn_on", "entity_id": "switch.porch"}),
              ("ha_call_service", {"domain": "shell_command", "service": "reboot"})),
        {"text": "Done."},
    ]
    bodies = ask(home, tmp_path / "requests.jsonl", steps, env={"HASS_TOKEN": TOKEN, "HASS_URL": standin.url})
    offered = {t["function"]["name"]: t["function"]["description"] for t in bodies[0]["tools"]}
    assert "ha_call_service" not in offered and "ha_call_service" in offered["tool_search"]   # deferred, as in main
    lights, kitchen, morning, missing, services, turned_on, wrong_domain, blocked = tool_results(bodies)

    assert lights == {"result": {"count": 2, "entities": [
        {"entity_id": "light.kitchen", "state": "off", "friendly_name": "Kitchen Light"},
        {"entity_id": "light.ceiling", "state": "off", "friendly_name": "Ceiling"}]}}
    # The area comes from the registries over the WebSocket: "Ceiling" never says it is in the kitchen.
    assert kitchen == {"result": {"count": 2, "entities": [
        {"entity_id": "light.kitchen", "state": "off", "friendly_name": "Kitchen Light", "area": "Kitchen"},
        {"entity_id": "light.ceiling", "state": "off", "friendly_name": "Ceiling", "area": "Kitchen",
         "device": "Hue Bridge"}]}}
    assert [m["type"] for m in standin.ws_messages] == [
        "config/area_registry/list", "config/device_registry/list", "config/entity_registry/list"]
    state = morning["result"]
    assert state["attributes"]["last_triggered_local"] == "2026-12-01T06:00:00+01:00"   # the instance's zone
    assert state["last_changed"] == "2026-12-01T18:30:00.123456+00:00"
    assert state["last_changed_local"] == "2026-12-01T19:30:00.123456+01:00"
    assert missing == {"error": "Failed to get state for light.nope: 404, message='{\"message\": \"Entity not "
                                f"found.\"}}', url='{standin.url}/api/states/light.nope'"}
    assert services == {"result": {"count": 1, "domains": [{"domain": "light", "services": {
        "turn_on": {"description": "Turn on one or more lights.",
                    "fields": {"brightness": "Number indicating brightness.",
                               "color_name": "A human-readable color name."}},
        "turn_off": {"description": "Turn off one or more lights."},
        "toggle": {"description": "Toggle one or more lights."}}}]}}

    assert turned_on["result"]["success"] is True and turned_on["result"]["service"] == "light.turn_on"
    assert turned_on["result"]["affected_entities"][0]["entity_id"] == "light.kitchen"
    assert standin.states["light.kitchen"]["state"] == "on"
    assert standin.states["light.kitchen"]["attributes"]["brightness"] == 200
    assert wrong_domain == {"result": {"success": False, "service": "light.turn_on", "affected_entities": [],
                                       "error": "light.turn_on affected no entities: switch.porch exists but is in "
                                                "the 'switch' domain, not 'light'. Service calls only affect entities "
                                                "of their own domain — call switch.turn_on instead."}}
    assert blocked == {"error": "Service domain 'shell_command' is blocked for security. Blocked domains: "
                                "command_line, hassio, pyscript, python_script, rest_command, shell_command"}
    assert not standin.called("POST", r"/api/services/shell_command/.*")


def test_the_operator_lists_refuse_before_anything_is_sent(home: Path, standin: StandIn, tmp_path: Path) -> None:
    # The allowlist is a plugin setting, set the way `hermes plugins config` says; the denylist and the cap come
    # from the variables the previous plugin read.
    done = hermes(home, "config", "set", "plugins.entries.homeassistant.settings.entity_allowlist",
                  '["light.*", "lock.*", "sensor.*"]')
    assert done.returncode == 0, done.stdout + done.stderr
    steps = [
        calls(("ha_list_entities", {}),
              ("ha_list_entities", {"max": 10}),
              ("ha_get_state", {"entity_id": "switch.porch"}),
              ("ha_get_state", {"entity_id": "lock.front_door"}),
              ("ha_call_service", {"domain": "lock", "service": "unlock", "entity_id": "lock.front_door"}),
              ("ha_call_service", {"domain": "light", "service": "turn_off"}),
              ("ha_call_service", {"domain": "light", "service": "turn_on", "data": {"area_id": "kitchen"}}),
              ("ha_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.kitchen"})),
        {"text": "Done."},
    ]
    env = {"HASS_TOKEN": TOKEN, "HASS_URL": standin.url, "HASS_ENTITY_DENYLIST": "lock.*", "HASS_MAX_ENTITIES": "2"}
    bodies = ask(home, tmp_path / "requests.jsonl", steps, env=env)
    capped, wider, not_allowed, denied, unlock, untargeted, by_area, allowed = tool_results(bodies)

    assert capped == {"result": {"count": 2, "entities": [
        {"entity_id": "light.kitchen", "state": "off", "friendly_name": "Kitchen Light"},
        {"entity_id": "light.ceiling", "state": "off", "friendly_name": "Ceiling"}],
        "truncated": True, "truncated_note": "Showing first 2 of 3 matching entities. Refine with domain/area/name "
                                             "filters or an explicit entity_ids list, or pass a larger max."}}
    assert [e["entity_id"] for e in wider["result"]["entities"]] == ["light.kitchen", "light.ceiling",
                                                                      "sensor.office_temp"]
    assert not_allowed == {"error": "switch.porch is excluded by operator config (not in HASS_ENTITY_ALLOWLIST). Use "
                                    "ha_list_entities with a filter to discover an alternative entity, or ask the "
                                    "operator to adjust the allow/deny lists."}
    assert denied["error"].startswith("lock.front_door is excluded by operator config (excluded by "
                                      "HASS_ENTITY_DENYLIST).")
    assert unlock == {"error": "Refused by operator config: lock.front_door is excluded by HASS_ENTITY_DENYLIST "
                               f"(pattern 'lock.*'); lock.unlock refused. {GUIDE}"}
    assert untargeted == {"error": "Refused by operator config: light.turn_off names no entity, so it could act on "
                                   "every light entity while HASS_ENTITY_ALLOWLIST/HASS_ENTITY_DENYLIST are set. "
                                   f"{GUIDE}"}
    assert by_area == {"error": "Refused by operator config: light.turn_on targets by area_id, which cannot be "
                                f"checked against HASS_ENTITY_ALLOWLIST/HASS_ENTITY_DENYLIST. {GUIDE}"}
    assert allowed["result"]["success"] is True
    assert standin.called("POST", r"/api/services/.*") == [{"entity_id": "light.kitchen"}]
    assert not standin.called("GET", r"/api/states/(switch|lock)\..*")


def _platform(home: Path, extra: dict[str, Any], token: str = TOKEN) -> Any:
    """The adapter, built the way the gateway builds a plugin platform."""
    from hermes.core.home import Home
    from hermes.gateway.config import PlatformSettings
    from hermes.plugins import Plugins
    from hermes.plugins.bindings.gateway import platform_specs

    plugins = Plugins.open(Home.at(home), {})
    specs, clashes = platform_specs(plugins, frozenset())
    assert clashes == [] and [s.name for s in specs] == ["homeassistant"] and specs[0].env == ("HASS_TOKEN",)
    from hermes.core.secret import Secret

    settings = PlatformSettings(name="homeassistant", token=Secret(token), extra=extra, secrets={"HASS_TOKEN": token})
    return specs[0].load()(settings, Home.at(home))


def test_the_platform_forwards_state_changes_and_answers_as_notifications(home: Path, standin: StandIn) -> None:
    from hermes_plugin.platform import ChatRef, ChatType, Inbound, Outbound, Outcome, ReplyTarget, Sender

    write_home(home, env={"HASS_TOKEN": TOKEN, "HASS_URL": standin.url})   # the URL from the old variable
    adapter = _platform(home, {"watch_domains": ["light", "binary_sensor"], "ignore_entities": ["light.ceiling"],
                               "cooldown_seconds": 60})
    got: list[Inbound] = []

    async def scenario() -> tuple[str | None, Any]:
        async def sink(inbound: Inbound) -> None:
            got.append(inbound)

        identity = await adapter.connect()
        listening = asyncio.create_task(adapter.listen(sink))
        await asyncio.to_thread(standin.wait, standin.subscribed)
        began = time.time()
        standin.set_state("switch.porch", "off")              # not watched
        standin.set_state("light.ceiling", "on")              # ignored
        standin.set_state("light.kitchen", "on")              # forwarded
        standin.set_state("light.kitchen", "off")             # inside the cooldown
        standin.set_state("climate.office", "heat", temperature=23)   # not watched either
        standin.set_state("binary_sensor.door", "on", friendly_name="Front Door")
        standin.set_state("binary_sensor.door", "off")        # cooldown again
        standin.set_state("light.hall", "on", friendly_name="Hall")
        for _ in range(300):
            if len(got) >= 3:
                break
            await asyncio.sleep(0.02)
        sent = await adapter.send(Outbound(ReplyTarget(got[0].chat), text="The kitchen light is **on**."))
        await adapter.close()
        await asyncio.wait_for(listening, 5)   # returns after close, without raising
        assert all(began - 1 <= inbound.at <= time.time() + 1 for inbound in got)
        return identity.name, sent

    name, sent = asyncio.run(scenario())
    assert name == "Home Assistant 2026.12.0"
    events = ChatRef("homeassistant", "ha_events", ChatType.CHANNEL, name="Home Assistant Events")
    assert [(i.chat, i.sender, i.text, i.addressed) for i in got] == [
        (events, Sender("homeassistant", "Home Assistant"), "[Home Assistant] Kitchen Light: turned on", True),
        (events, Sender("homeassistant", "Home Assistant"),
         "[Home Assistant] Front Door (binary_sensor.door): changed from 'unknown' to 'on'", True),
        (events, Sender("homeassistant", "Home Assistant"),
         "[Home Assistant] Hall (light.hall): changed from 'unknown' to 'on'", True)]
    assert got[0].message_id.startswith("ha_light.kitchen_2026-") and len({i.message_id for i in got}) == 3
    assert sent.outcome is Outcome.OK and sent.message_id
    assert standin.notifications == [{"title": "Hermes Agent", "message": "The kitchen light is **on**.",
                                      "notification_id": "hermes_agent"}]


def test_a_rejected_token_or_a_url_without_scheme_keeps_the_platform_down(home: Path, standin: StandIn) -> None:
    from hermes_plugin.platform import Fatal

    write_home(home, env={"HASS_TOKEN": "wrong", "HASS_URL": standin.url})

    async def connect(adapter: Any) -> str:
        try:
            await adapter.connect()
        except Fatal as fatal:
            return str(fatal)
        finally:
            await adapter.close()
        return "connected"

    assert asyncio.run(connect(_platform(home, {}, token="wrong"))).startswith(
        "Home Assistant rejected HASS_TOKEN (Invalid access token or password)")
    assert standin.auth_failures == 1
    no_scheme = asyncio.run(connect(_platform(home, {"url": "homeassistant.local:8123"})))
    assert no_scheme.startswith("Home Assistant URL 'homeassistant.local:8123' has no http:// or https:// scheme")


def _log_says(home: Path, text: str, timeout: float = 30) -> str:
    log = home / "logs" / "gateway.log"
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if log.exists() and text in (content := log.read_text()):
            return content
        time.sleep(0.05)
    raise AssertionError(f"{text!r} never logged:\n" + (log.read_text() if log.exists() else ""))


def test_a_real_gateway_answers_a_state_change_with_a_notification(home: Path, standin: StandIn,
                                                                   tmp_path: Path) -> None:
    log = tmp_path / "requests.jsonl"
    server = fake_provider.serve([calls(("ha_get_state", {"entity_id": "light.kitchen"})),
                                  {"text": "Welcome home: the kitchen light is on."}], log)
    # The previous plugin's events bypassed the user allowlist (`trusted_inbound`) and core never asked an event
    # platform for a home channel; plugin API 1 declares neither, so the user allows the events chat and names it
    # as the home channel (README.md, PORTING.md).
    config = ("platforms:\n  homeassistant:\n    group_allowed_chats: [ha_events]\n    home_channel: ha_events\n"
              "    extra:\n      watch_domains: [light]\n")
    write_home(home, env={"HASS_TOKEN": TOKEN, "HASS_URL": standin.url}, config=config,
               model_port=server.server_address[1])
    env = environ(home) | {"HERMES_GATEWAY_LOCK_DIR": str(tmp_path / "locks")}
    proc = subprocess.Popen([HERMES, "gateway", "run", "-v"], env=env, cwd=home, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL)
    try:
        _log_says(home, "homeassistant connected as Home Assistant 2026.12.0")
        standin.wait(standin.subscribed)
        standin.set_state("light.kitchen", "on")
        standin.wait(lambda: any("Welcome" in n["message"] for n in standin.notifications), timeout=60)
        assert standin.notifications == [{"title": "Hermes Agent", "message": "Welcome home: the kitchen light is on.",
                                          "notification_id": "hermes_agent"}]
        bodies = [json.loads(line)["body"] for line in log.read_text().splitlines() if line]
        turns = [b for b in bodies if b.get("tools")]
        assert "[Home Assistant] Kitchen Light: turned on" in json.dumps(turns[0]["messages"][-1])
        state = json.loads([m for m in turns[1]["messages"] if m["role"] == "tool"][-1]["content"])
        assert state["result"]["entity_id"] == "light.kitchen" and state["result"]["state"] == "on"   # a tool, too
    finally:
        proc.terminate()
        proc.wait(timeout=20)
        server.shutdown()
        server.server_close()
