"""Home Assistant for Hermes (plugin API 1).

Hermes imports this directory as a package under its own namespace, so the modules import each other
relatively. Nothing is imported here: `plugin.toml` names the code (`tools:*`, `adapter:create`) and Hermes
imports each module the first time it is needed.
"""
