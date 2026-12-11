"""The Hermes plugin API: the only part of Hermes a plugin imports.

- `plugin.toml` and its parse: `Manifest` and one class per contribution kind (`Tool`, `Hook`,
  `PromptSection`, `Command`, `CliCommand`, `Platform`, `ModelProvider`, `Backend`, `McpServer`, `Rpc`,
  `SessionEnv`, `Task`, `Page`, `Setting`, `Secret`), `load_manifest`, `parse_manifest`, `ManifestError`.
- `API_VERSION`, `ApiVersion`: the API's own version and the rule for which plugins a host loads.
- What handlers are handed: `Plugin` (the plugin's handle in one profile), `ToolCall`, `CommandCall`,
  `RpcCall`, `CliContext`, `PromptFacts`, `SessionFacts`, `Sessions`, `Completion`; what they raise:
  `PluginError`, `ToolError`, `RpcError`, `NoModel`.
- `hermes_plugin.hooks`: the events a hook can run at, and its answers (`Block`, `Rewrite`).
- `hermes_plugin.platform`: the chat-platform adapter contract the gateway serves.
- `hermes_plugin.provider` (1.1): a model provider's own transport and sign-in (`ProviderCall`, `ProviderError`,
  `Credential`, `SignIn`).
- `hermes_plugin.testing`: a `Plugin` and calls for a plugin's own tests, without Hermes.

Standard library only. Names load on first use, so importing the package costs nothing.
"""

from __future__ import annotations

import importlib
from typing import TYPE_CHECKING, Any

_WHERE = {
    "API_VERSION": "_api", "ApiVersion": "_api",
    "Backend": "_manifest", "CliCommand": "_manifest", "Command": "_manifest", "Hook": "_manifest",
    "MANIFEST_NAME": "_manifest", "Manifest": "_manifest", "ManifestError": "_manifest",
    "McpServer": "_manifest", "ModelProvider": "_manifest", "Page": "_manifest", "Platform": "_manifest",
    "Problem": "_manifest", "PromptSection": "_manifest", "Ref": "_manifest", "Rpc": "_manifest",
    "Secret": "_manifest", "SessionEnv": "_manifest", "Setting": "_manifest", "Task": "_manifest",
    "Tool": "_manifest",
    "CliContext": "_context", "CommandCall": "_context", "Completion": "_context", "NoModel": "_context",
    "Plugin": "_context", "PluginError": "_context", "PromptFacts": "_context", "RpcCall": "_context",
    "RpcError": "_context", "SessionFacts": "_context", "Sessions": "_context", "ToolCall": "_context",
    "ToolError": "_context",
}
_RENAMED = {"load_manifest": ("_manifest", "load"), "parse_manifest": ("_manifest", "parse")}

__all__ = [
    "API_VERSION",
    "MANIFEST_NAME",
    "ApiVersion",
    "Backend",
    "CliCommand",
    "CliContext",
    "Command",
    "CommandCall",
    "Completion",
    "Hook",
    "Manifest",
    "ManifestError",
    "McpServer",
    "ModelProvider",
    "NoModel",
    "Page",
    "Platform",
    "Plugin",
    "PluginError",
    "Problem",
    "PromptFacts",
    "PromptSection",
    "Ref",
    "Rpc",
    "RpcCall",
    "RpcError",
    "Secret",
    "SessionEnv",
    "SessionFacts",
    "Sessions",
    "Setting",
    "Task",
    "Tool",
    "ToolCall",
    "ToolError",
    "load_manifest",
    "parse_manifest",
]


def __getattr__(name: str) -> Any:
    if name in _WHERE:
        module, attribute = _WHERE[name], name
    elif name in _RENAMED:
        module, attribute = _RENAMED[name]
    else:
        raise AttributeError(f"module 'hermes_plugin' has no attribute {name!r}")
    value = getattr(importlib.import_module(f"hermes_plugin.{module}"), attribute)
    globals()[name] = value
    return value


if TYPE_CHECKING:
    from hermes_plugin._api import API_VERSION, ApiVersion
    from hermes_plugin._context import (
        CliContext,
        CommandCall,
        Completion,
        NoModel,
        Plugin,
        PluginError,
        PromptFacts,
        RpcCall,
        RpcError,
        SessionFacts,
        Sessions,
        ToolCall,
        ToolError,
    )
    from hermes_plugin._manifest import (
        MANIFEST_NAME,
        Backend,
        CliCommand,
        Command,
        Hook,
        Manifest,
        ManifestError,
        McpServer,
        ModelProvider,
        Page,
        Platform,
        Problem,
        PromptSection,
        Ref,
        Rpc,
        Secret,
        SessionEnv,
        Setting,
        Task,
        Tool,
    )
    from hermes_plugin._manifest import load as load_manifest
    from hermes_plugin._manifest import parse as parse_manifest
