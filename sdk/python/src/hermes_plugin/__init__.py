"""The Hermes plugin API: the only part of Hermes a plugin imports.

- `plugin.toml` and its parse: `Manifest` and one class per contribution kind (`Tool`, `Hook`,
  `PromptSection`, `Command`, `CliCommand`, `Platform`, `ModelProvider`, `Backend`, `McpServer`, `Rpc`,
  `Http`, `Blueprint`, `BlueprintSlot`, `SessionEnv`, `Task`, `Page`, `Setting`, `Secret`),
  `load_manifest`, `parse_manifest`, `ManifestError`.
- `API_VERSION`, `ApiVersion`: the API's own version and the rule for which plugins a host loads.
- What handlers are handed: `Plugin` (the plugin's handle in one profile), `ToolCall`, `CommandCall`,
  `RpcCall`, `CliContext`, `PromptFacts`, `SessionFacts`, `Sessions`, `Completion`, `UrlVerdict`; what they raise:
  `PluginError`, `ToolError`, `RpcError`, `NoModel`.
- `hermes_plugin.hooks`: the events a hook can run at, and its answers (`Block`, `Rewrite`).
- `hermes_plugin.memory`: the conversation hooks and registration adapter for a memory backend.
- `hermes_plugin.delegation` (1.6): a delegation backend (`delegation.backend`): per-task parameters and routes.
- `hermes_plugin.browser` (1.6): a browser holding its own pages (`browser_page`), where `browser_vault` fills.
- `hermes_plugin.platform`: the chat-platform adapter contract the gateway serves.
- `hermes_plugin.http` (1.5): a plugin's HTTP routes on the gateway's listener (`HttpRequest`,
  `HttpResponse`, `HttpError`).
- `hermes_plugin.provider` (1.1): a model provider's own transport and sign-in (`ProviderCall`, `ProviderError`,
  `Credential`, `SignIn`).
- `hermes_plugin.testing`: a `Plugin` and calls for a plugin's own tests, without Hermes.

Standard library only. Names load on first use, so importing the package costs nothing.
"""

import importlib
from typing import TYPE_CHECKING, Any

_WHERE = {
    "API_VERSION": "_internal.api_version", "ApiVersion": "_internal.api_version",
    "Backend": "_internal.manifest", "CliCommand": "_internal.manifest", "Command": "_internal.manifest", "Hook": "_internal.manifest",
    "MANIFEST_NAME": "_internal.manifest", "Manifest": "_internal.manifest", "ManifestError": "_internal.manifest",
    "McpServer": "_internal.manifest", "ModelProvider": "_internal.manifest", "Page": "_internal.manifest", "Platform": "_internal.manifest",
    "Problem": "_internal.manifest", "PromptSection": "_internal.manifest", "Ref": "_internal.manifest", "Rpc": "_internal.manifest",
    "Secret": "_internal.manifest", "SessionEnv": "_internal.manifest", "Setting": "_internal.manifest", "Task": "_internal.manifest",
    "Tool": "_internal.manifest", "Blueprint": "_internal.manifest", "BlueprintSlot": "_internal.manifest",
    "Http": "_internal.manifest",
    "BackendInfo": "_internal.context", "Backends": "_internal.context", "ChildPython": "_internal.context",
    "Choice": "_internal.context", "Cron": "_internal.context",
    "CliUI": "_internal.context", "ModelFacts": "_internal.context", "Profiles": "_internal.context",
    "ProviderRow": "_internal.context",
    "CliContext": "_internal.context", "CommandCall": "_internal.context", "Completion": "_internal.context", "NoModel": "_internal.context",
    "Plugin": "_internal.context", "PluginError": "_internal.context", "PromptFacts": "_internal.context", "RpcCall": "_internal.context",
    "RpcError": "_internal.context", "SettingError": "_internal.context", "JsonValue": "_internal.context", "SessionFacts": "_internal.context", "Sessions": "_internal.context", "ToolCall": "_internal.context",
    "ToolError": "_internal.context",
    "UrlRefusal": "_internal.context", "UrlVerdict": "_internal.context",
}
_RENAMED = {"load_manifest": ("_internal.manifest", "load"), "parse_manifest": ("_internal.manifest", "parse"),
            "BACKEND_FAMILIES": ("_internal.backends", "FAMILIES")}

__all__ = [
    "API_VERSION",
    "BACKEND_FAMILIES",
    "MANIFEST_NAME",
    "ApiVersion",
    "Backend",
    "BackendInfo",
    "Backends",
    "Blueprint",
    "BlueprintSlot",
    "ChildPython",
    "Choice",
    "CliCommand",
    "CliContext",
    "CliUI",
    "Command",
    "CommandCall",
    "Completion",
    "Cron",
    "Hook",
    "Http",
    "JsonValue",
    "Manifest",
    "ManifestError",
    "McpServer",
    "ModelFacts",
    "ModelProvider",
    "NoModel",
    "Page",
    "Platform",
    "Plugin",
    "PluginError",
    "Problem",
    "Profiles",
    "PromptFacts",
    "PromptSection",
    "ProviderRow",
    "Ref",
    "Rpc",
    "RpcCall",
    "RpcError",
    "Secret",
    "SessionEnv",
    "SessionFacts",
    "Sessions",
    "Setting",
    "SettingError",
    "Task",
    "Tool",
    "ToolCall",
    "ToolError",
    "UrlRefusal",
    "UrlVerdict",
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
    from hermes_plugin._internal.api_version import API_VERSION, ApiVersion
    from hermes_plugin._internal.backends import FAMILIES as BACKEND_FAMILIES
    from hermes_plugin._internal.context import (
        BackendInfo,
        Backends,
        ChildPython,
        Choice,
        CliContext,
        CliUI,
        CommandCall,
        Completion,
        Cron,
        JsonValue,
        ModelFacts,
        NoModel,
        Plugin,
        PluginError,
        Profiles,
        PromptFacts,
        ProviderRow,
        RpcCall,
        RpcError,
        SessionFacts,
        Sessions,
        SettingError,
        ToolCall,
        ToolError,
        UrlRefusal,
        UrlVerdict,
    )
    from hermes_plugin._internal.manifest import (
        MANIFEST_NAME,
        Backend,
        Blueprint,
        BlueprintSlot,
        CliCommand,
        Command,
        Hook,
        Http,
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
    from hermes_plugin._internal.manifest import load as load_manifest
    from hermes_plugin._internal.manifest import parse as parse_manifest

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["browser", "delegation", "hooks", "http", "ids", "memory", "platform", "provider", "terminal",
            "testing"]
