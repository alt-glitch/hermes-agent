"""Tool specs: web_search, web_extract. Schemas: ``web.json``."""

from tools.spec import ToolSpec


def handle_web_search(args, **kw):
    from tools.web_tools import web_search_tool

    return web_search_tool(args.get("query", ""), limit=args.get("limit", 5))


def handle_web_extract(args, **kw):
    from tools.web_tools import web_extract_tool

    return web_extract_tool(
        args.get("urls", [])[:5] if isinstance(args.get("urls"), list) else [],
        "markdown",
        char_limit=args.get("char_limit"),
    )


def specs(s):
    return (
        ToolSpec(
            name="web_search",
            toolset="web",
            schema=s["web_search"],
            handler="tools.specs.web:handle_web_search",
            available="tools.web_tools_selection:check_web_api_key",
            requires_env=(
                "EXA_API_KEY",
                "PARALLEL_API_KEY",
                "TAVILY_API_KEY",
                "PERPLEXITY_API_KEY",
                "KEENABLE_API_KEY",
                "FIRECRAWL_API_KEY",
                "FIRECRAWL_API_URL",
                "FIRECRAWL_GATEWAY_URL",
                "PERPLEXITY_GATEWAY_URL",
                "TOOL_GATEWAY_DOMAIN",
                "TOOL_GATEWAY_SCHEME",
                "TOOL_GATEWAY_USER_TOKEN",
            ),
            emoji="🔍",
            max_result_chars=100000,
        ),
        ToolSpec(
            name="web_extract",
            toolset="web",
            schema=s["web_extract"],
            handler="tools.specs.web:handle_web_extract",
            available="tools.web_tools_selection:check_web_api_key",
            is_async=True,
            requires_env=(
                "EXA_API_KEY",
                "PARALLEL_API_KEY",
                "TAVILY_API_KEY",
                "PERPLEXITY_API_KEY",
                "KEENABLE_API_KEY",
                "FIRECRAWL_API_KEY",
                "FIRECRAWL_API_URL",
                "FIRECRAWL_GATEWAY_URL",
                "PERPLEXITY_GATEWAY_URL",
                "TOOL_GATEWAY_DOMAIN",
                "TOOL_GATEWAY_SCHEME",
                "TOOL_GATEWAY_USER_TOKEN",
            ),
            emoji="📄",
            max_result_chars=100000,
        ),
    )
