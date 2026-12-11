"""Spotify for Hermes, written against plugin API 1.

Hermes reads `plugin.toml` to learn what this plugin offers (seven tools, `hermes spotify`, `/spotify`) and
imports a module only when one of the handlers it names is called. Nothing here registers anything.

    auth.py      the login: settings, tokens in the plugin's data folder, refresh, status, logout
    loopback.py  the local callback listener the browser is sent back to (http, or https self-signed)
    selfsigned.py  a self-signed certificate for that listener, made with the standard library
    client.py    the Spotify Web API over urllib: auth headers, the 401 refresh, error wording, ids
    tools.py     the seven tools
    cli.py       `hermes spotify login|status|logout`
    slash.py     `/spotify play|pause|skip|np|queue`
"""
