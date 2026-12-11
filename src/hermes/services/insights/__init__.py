"""`hermes insights` and `/insights`: what the stored history says about a profile's usage over a
window of days (tokens, cost, models, platforms, tools, skills, activity, notable sessions).

- `history`: the reads of `state.db` (read-only), parsed once into typed rows (`History`).
- `pricing`: offline cost estimates per billing route (`PriceBook`) over `pricing.json`, the
  bundled list prices, and the catalogs cached in the home; `cost_label`.
- `report`: the arithmetic (`build` -> `Report`).
- `render`: the terminal page (`terminal`) and the chat-app form (`chat`).
- `command`: the CLI handler, `generate` (home -> `Report`), `terminal_text` and `parse_args` (shared with the
  terminal's `/insights`, bound in `hermes.cli.slash.terminal`).
"""

from hermes.services.insights.command import generate, insights_command, parse_args, terminal_text
from hermes.services.insights.pricing import CostStatus, Estimate, PriceBook, Tokens, cost_label
from hermes.services.insights.render import chat, terminal
from hermes.services.insights.report import Report

__all__ = ["CostStatus", "Estimate", "PriceBook", "Report", "Tokens", "chat", "cost_label", "generate",
           "insights_command", "parse_args", "terminal", "terminal_text"]

# The submodules other packages may import (scripts/lint/boundaries.py checks it).
__all__ += ["command", "history", "pricing", "render", "report"]
