"""web_search and web_extract over the vendors `main` ships, behind one selection ladder.

- `_tool`: the two handlers and the extract pipeline (secret-URL refusal, SSRF guard, blocklist,
  cache, vendor call, keyless rescue, redirect re-judgement, truncate-and-store).
- `_select`: the one ladder from config and credentials to a vendor (`search_vendor`, `extract_vendor`;
  `hermes doctor` names what they pick).
- `_vendors`: one row per vendor and its HTTP calls; `_firecrawl`, `_xai`, `_ddgs` the larger ones.
- `_keyless`: the anonymous free-tier ring (Exa and Parallel MCP, Firecrawl cloud, Keenable).
- `_cache`: the per-conversation search memo and the on-disk extract cache under `cache/web/`.
- `_pages`: what the model is shown of a page (head+tail window, saved full text, image placeholders).
- `_settings`: `WebSettings` (the `web.*` keys and selection, parsed once) and `Endpoints`.
- `_shapes`: result shapes and origin-status reading.
"""

from hermes.tools.web._keyless import Ring
from hermes.tools.web._select import extract_vendor, search_vendor
from hermes.tools.web._settings import Endpoints, WebSettings
from hermes.tools.web._tool import extract_with, search_with, web_extract, web_search
from hermes.tools.web._vendors import ORIGINS

__all__ = ["ORIGINS", "Endpoints", "Ring", "WebSettings", "extract_vendor", "extract_with", "search_vendor",
           "search_with", "web_extract", "web_search"]
