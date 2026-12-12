"""`hermes insights` and `/insights`: what the stored history says about a profile's usage over a
window of days (tokens, cost, models, platforms, tools, skills, activity, notable sessions).

- `history`: the reads of `state.db` (read-only), parsed once into typed rows (`History`).
- `pricing`: offline cost estimates per billing route (`PriceBook`) over `pricing.json`, the
  bundled list prices, and the catalogs cached in the home; `cost_label`.
- `report`: the arithmetic (`build` -> `Report`).
- `render`: the terminal page (`terminal`) and the chat-app form (`chat`).
- `command`: the CLI handler, the terminal's slash handler, `generate` (home -> `Report`).
"""

from hermes.services.insights.command import generate, insights_command, parse_args, slash_insights
from hermes.services.insights.pricing import CostStatus, Estimate, PriceBook, Tokens, cost_label
from hermes.services.insights.render import chat, terminal
from hermes.services.insights.report import Report
from hermes.store import usage as history

__all__ = ["CostStatus", "Estimate", "PriceBook", "Report", "Tokens", "chat", "cost_label", "generate",
           "insights_command", "parse_args", "slash_insights", "terminal"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["command", "history", "pricing", "render", "report"]
