"""Hermes for Tern.

`hermes tern [flags]` runs this plugin's frontend (`frontend/dist/entry.js`) in the terminal, which draws the
chat with Tern's own components over the Tern Surface Protocol and dials this profile's Hermes itself
(`launch/launcher.py`). Everything Hermes needs to know about the plugin is in `plugin.toml`; the modules here
are the code it names: `launch/` runs in the user's shell, `gateway/` in the Hermes process that serves the
sessions, `shared/` in both.
"""
