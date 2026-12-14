# ElevenLabs Music for Hermes Agent

Make songs and instrumentals from a prompt (3 seconds to 10 minutes, vocals in many languages), write exact lyrics and
structure with composition plans (a free plan draft, then generate), edit, extend, loop or re-style earlier songs,
split any song into stems, and score videos, with the [ElevenLabs Music API](https://elevenlabs.io/docs/overview/capabilities/music).

| Tool | What it does | Billed |
|---|---|---|
| `elevenlabs_music_compose` | A song or instrumental from a prompt | by length |
| `elevenlabs_music_draft_plan` | ElevenLabs writes a composition plan: sections, lyrics, styles, durations | free |
| `elevenlabs_music_compose_plan` | Generate from a plan: exact lyrics and structure, edits of earlier songs | by length |
| `elevenlabs_music_upload` | Store your own song at ElevenLabs so the plan tool can edit it | like a generation |
| `elevenlabs_music_stems` | Split a track or audio file into 2 or 6 stems | by length |
| `elevenlabs_music_from_video` | Background music timed to 1-10 videos | by length |
| `elevenlabs_music_finetunes` | The Music finetunes your account can use | free |
| `elevenlabs_music_job` | Check on or wait for a generation running in the background | free |

Each tool hands the agent `MEDIA:` lines for the files it made (in the profile's `cache/generated/audio/`); they
arrive as attachments on the messaging platforms and play in Hermes Desktop. The bundled `elevenlabs-music` skill
covers prompting, plans and edits.

Set `ELEVENLABS_API_KEY` (`hermes config set ELEVENLABS_API_KEY <key>`; the same key Hermes's ElevenLabs voice uses).
The Music API needs a paid ElevenLabs plan. A generation runs in the background: the tool waits up to about five
minutes in the terminal and local apps, `chat_app_wait_seconds` (20) in chat apps, where the agent says it started and
sends the song when it is done.

Settings (`plugins.entries.elevenlabs-music.settings.*`): `music_model` (music_v2_5, music_v2, music_v1),
`output_format` (MP3 or Opus), `store_for_editing` (true), `chat_app_wait_seconds` (0-240), `api_base_url` (an
ElevenLabs data-residency endpoint).
