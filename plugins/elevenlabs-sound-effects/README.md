# ElevenLabs Sound Effects for Hermes

One tool over the [ElevenLabs Sound Effects API](https://elevenlabs.io/docs/capabilities/sound-effects) and a
sound-design skill. Written against Hermes plugin API 1.4. Coming from the previous version? Nothing to do: your
key, settings and enabled state carry over; [PORTING.md](PORTING.md) lists what changed.

| Tool | What it does |
|---|---|
| `elevenlabs_sound_effect` | Turns a text description into an audio file (0.5 to 30 seconds, optionally a seamless loop) |

The result carries a `MEDIA:` line; put in a reply, the file is sent as an attachment on the messaging
platforms, plays in Hermes Desktop and is shown as a path in the terminal.

The skill `elevenlabs-sound-effects:elevenlabs-sound-design` covers prompting, loops, formats per destination
and sound packs. Its `scripts/sfx_tool.py` post-processes locally with ffmpeg (no ElevenLabs credits).

## Install

```bash
hermes plugins install elevenlabs-sound-effects --enable
hermes config set ELEVENLABS_API_KEY <key>
```

The key is the one Hermes' ElevenLabs voice uses (create it under **Profile → API keys** at
<https://elevenlabs.io/app/settings/api-keys>; a restricted key needs the **Sound Effects** permission). The tool is
offered to the model only while the key is set.

## Settings

`hermes config set plugins.entries.elevenlabs-sound-effects.settings.<key> <value>`:

| Setting | Default | Choices |
|---|---|---|
| `sound_model` | `eleven_text_to_sound_v2` | `eleven_text_to_sound_v2`, `eleven_text_to_sound_v3` |
| `output_format` | `mp3_44100_128` | `mp3_44100_128`, `mp3_44100_192`, `opus_48000_128`, `opus_48000_192`, `wav_44100`, `wav_48000` |
| `api_base_url` | `https://api.elevenlabs.io` | a data-residency endpoint, e.g. `https://api.eu.residency.elevenlabs.io` |

The model picks per call: `prompt` (at most 450 characters), `duration_seconds` (0.5 to 30; omitted, ElevenLabs
picks one at a flat price), `loop`, `prompt_influence` (0 to 1) and `model`. A length written in the prompt
without `duration_seconds` is refused before anything is billed.

## Files

Each sound is saved to `<profile>/cache/generated/audio/sfx_<description>_<timestamp>_<id>.<ext>` and never
overwrites another. Each generation appends one line to `<profile>/plugin-data/elevenlabs-sound-effects/sounds.jsonl`
(prompt, lengths, settings, file name, size, billed characters, session). Nothing in it leaves your machine.

## Cost and privacy

Every call is a paid ElevenLabs generation. What leaves your machine: the description and the parameters above,
sent to `api_base_url` with your key, over https (plain http only to localhost).
