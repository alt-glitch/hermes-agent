# Home Assistant for Hermes

Connects Hermes to [Home Assistant](https://www.home-assistant.io/):

1. **Tools** (toolset `homeassistant`): `ha_list_entities`, `ha_get_state`, `ha_list_services`,
   `ha_call_service` let the agent read and control your devices over the REST API. They are offered only
   when `HASS_TOKEN` is set.
2. **Gateway platform `homeassistant`**: forwards state changes from Home Assistant's event bus to the agent
   (`[Home Assistant] Kitchen Light: turned on`), with domain/entity filters and a per-entity cooldown. The
   agent's replies appear as a persistent notification titled "Hermes Agent".

## Install

```bash
hermes plugins install homeassistant            # from the catalog, or a path / git URL
hermes plugins enable homeassistant             # or install with --enable
hermes plugins doctor homeassistant             # imports it and checks everything it declares
```

It needs no package beyond Hermes itself (`websockets`, which Hermes ships).

## Configure

Create a Long-Lived Access Token in Home Assistant (your profile, "Long-Lived Access Tokens") and put it in the
profile's `.env`:

```bash
HASS_TOKEN=your-long-lived-access-token
HASS_URL=http://192.168.1.100:8123        # default: http://homeassistant.local:8123
```

`hermes plugins config homeassistant` lists every setting. Set one with
`hermes config set plugins.entries.homeassistant.settings.<key> <value>`; the variables of the previous
plugin still work when the setting is unset:

| Setting | Variable | Default | Meaning |
|---|---|---|---|
| `url` | `HASS_URL` | `http://homeassistant.local:8123` | Base URL of the instance |
| `entity_allowlist` | `HASS_ENTITY_ALLOWLIST` | none | Prefixes/globs the tools are limited to (list; the variable is comma-separated) |
| `entity_denylist` | `HASS_ENTITY_DENYLIST` | none | Prefixes/globs the tools never list, read or control (final veto) |
| `max_entities` | `HASS_MAX_ENTITIES` | no cap | Cap on `ha_list_entities` results (a per-call `max` overrides it) |
| `timezone` | | the instance's zone | Zone of the `*_local` timestamps `ha_get_state` adds |

With either list set, `ha_call_service` refuses calls on excluded entities, calls targeting
`area_id`/`device_id`/`floor_id`/`label_id` or `entity_id: all`, and calls naming no entity (except `notify.*`
and `persistent_notification.*`). It always refuses the domains `shell_command`, `command_line`,
`python_script`, `pyscript`, `hassio` and `rest_command`.

### The gateway platform

`hermes gateway` serves it when `HASS_TOKEN` is set. No event is forwarded until you watch something:

```yaml
platforms:
  homeassistant:
    group_allowed_chats: [ha_events]   # let the events in (they come from your instance, not a person)
    home_channel: ha_events            # no "set a home channel" notice
    extra:
      watch_domains: [climate, binary_sensor, light]
      watch_entities: [sensor.front_door_battery]
      ignore_entities: [sensor.uptime]
      cooldown_seconds: 30             # per entity
      ws_heartbeat_seconds: 30         # 0 turns the WebSocket ping off
      notification_id: hermes_agent    # "" creates a new notification per reply
```

These keys can also be plugin settings of the same name (`watch_domains`, `watch_entities`, `watch_all`,
`ignore_entities`, `cooldown_seconds`, `ws_heartbeat_seconds`, `notification_id`); a key in the platform
block wins. The gateway reconnects on its own when the socket drops.

Not available any more (see `PORTING.md`): routing events to another platform (`deliver`, `deliver_mode`)
and cron delivery with `deliver=homeassistant`.

## Security

The plugin talks only to the URL you configure, with your token, directly (no proxy). The allow/deny lists
guard these tools, not the token: give Hermes a Home Assistant user that can reach only what it needs.
