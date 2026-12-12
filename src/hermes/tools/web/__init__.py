"""web_search and web_extract over the vendors `main` ships, behind one selection ladder.

- `handlers`: the two handlers and the extract pipeline (secret-URL refusal, SSRF guard, blocklist,
  cache, vendor call, keyless rescue, redirect re-judgement, truncate-and-store).
- `selection`: the one ladder from config and credentials to a vendor (`search_vendor`, `extract_vendor`;
  `hermes doctor` names what they pick).
- `vendors`: one row per vendor and its HTTP calls; `firecrawl`, `xai`, `ddgs` the larger ones.
- `keyless`: the anonymous free-tier ring (Exa and Parallel MCP, Firecrawl cloud, Keenable).
- `cache`: the per-conversation search memo and the on-disk extract cache under `cache/web/`.
- `pages`: what the model is shown of a page (head+tail window, saved full text, image placeholders).
- `settings`: `WebSettings` (the `web.*` keys and selection, parsed once) and `Endpoints`.
- `shapes`: result shapes and origin-status reading.
- `x_search`: the x_search tool (xAI's X Search on the Responses API), beside the xAI web vendor it shares
  credentials with.
"""

from hermes.tools.web.handlers import extract_with, search_with, web_extract, web_search
from hermes.tools.web.keyless import Ring
from hermes.tools.web.selection import extract_vendor, search_vendor
from hermes.tools.web.settings import Endpoints, WebSettings
from hermes.tools.web.vendors import ORIGINS, VENDORS
from hermes.tools.web.x_search import x_search, x_search_with

__all__ = ["ORIGINS", "VENDORS", "Endpoints", "Ring", "WebSettings", "extract_vendor", "extract_with", "search_vendor",
           "search_with", "web_extract", "web_search", "x_search", "x_search_with"]
