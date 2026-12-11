# Spotify for Hermes

Seven tools over the Spotify Web API, `hermes spotify login|status|logout`, and a `/spotify` slash command.
Written against Hermes plugin API 1.1 (standard library only). Coming from the previous version? Your login
carries over (it stays in `auth.json`, `providers.spotify`); [PORTING.md](PORTING.md) lists what changed.

| Tool | What it does |
|---|---|
| `spotify_playback` | Play, pause, skip, seek, shuffle, repeat, volume, current state, recently played |
| `spotify_devices` | List Spotify Connect devices, transfer playback |
| `spotify_queue` | Read the queue, add to it |
| `spotify_search` | Search tracks, albums, artists, playlists, shows, episodes |
| `spotify_playlists` | List, read, create, edit playlists; add and remove items; upload a JPEG cover |
| `spotify_albums` | Album metadata and track lists |
| `spotify_library` | Saved tracks and albums: list, save, remove |

## Install and sign in

```bash
hermes plugins install spotify --enable
hermes spotify login
```

Spotify requires your own developer app. The first `hermes spotify login` walks you through it: create an
app at <https://developer.spotify.com/dashboard> with the redirect URI
`http://127.0.0.1:43827/spotify/callback` and **Web API** checked, then paste its Client ID (saved as the
plugin's `client_id` setting). Approve access in the browser; the tokens are kept in
Hermes' credential store (`<profile>/auth.json`, `providers.spotify`, readable only by you) and refreshed
automatically.

If your dashboard refuses the `http://` form, register `https://127.0.0.1:43827/spotify/callback` and set
it as the redirect URI: the listener then serves https with a self-signed certificate, so the browser warns
once; accept it, the connection never leaves your machine.

```bash
hermes spotify login [--client-id ID] [--redirect-uri URI] [--scope "..."] [--no-browser] [--timeout S]
hermes spotify status
hermes spotify logout
```

Over SSH, forward the callback port first (`ssh -N -L 43827:127.0.0.1:43827 user@host`) and run
`hermes spotify login --no-browser`.

## Settings

`hermes plugins config spotify` lists them; change one with
`hermes config set plugins.entries.spotify.settings.<key> <value>`.

| Setting | Variable fallback | Purpose |
|---|---|---|
| `client_id` | `HERMES_SPOTIFY_CLIENT_ID` | your Spotify app's Client ID |
| `redirect_uri` | `HERMES_SPOTIFY_REDIRECT_URI` | if you registered something other than the default |
| `default_device_name` | | the device playback targets when a call names no `device_id` |
| `api_base_url`, `accounts_base_url` | `HERMES_SPOTIFY_API_BASE_URL`, `..._ACCOUNTS_BASE_URL` | for tests only |

## `/spotify`

`/spotify play [query]` (no query resumes), `pause`, `skip`, `np` (now playing), `queue <track>`: one line
back, no agent turn. Without a login it answers "Spotify not configured — run `hermes spotify login`".

Search, playlists, albums, library and playback state work on a Free account; playback control needs
Premium and an active Spotify Connect device.
