"""The one shared-metrics answer: two keys in the profile's `config.yaml`, read and written here.

`telemetry.shared_metrics.enabled` (collect) and `.send` (upload once a day). Every surface's offer
has two answers and each sets both keys, plus `offer_version`: "Share with Nous" turns both on, "No
thanks" both off. The question counts as answered once either key is written; the shipped defaults
are not an answer. An off answer without `offer_version` 2 predates the type-ahead fix (an Enter
pressed during start-up could save it unseen), so it reads undecided with `reask` and is asked once
more; an opt-in, a collect-only answer from before included, stays decided. Sending never outlives
collection: `send` alone sends nothing (and says so in the log). The endpoint comes from config only,
never from the environment, and must be https (or http on loopback, for tests).

`save` is the only writer of the answer: the terminal's first-run offer, `hermes setup`, and the
Desktop all call it. After it writes, the consent windows are reconciled at once, and an off answer
drops the Desktop onboarding latches so nothing counted before survives into a later opt-in
(`main`'s `shared_metrics_consent.py`, fixes 58530cc7f5 and 4bb58d3d60).
"""

import logging
import shutil
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Final
from urllib.parse import urlparse

from hermes.core.config.store import ConfigStore
from hermes.core.config.yaml import Document
from hermes.telemetry.sender import DEFAULT_ENDPOINT, observe
from hermes.telemetry.store import Store

logger = logging.getLogger(__name__)

OFFER_VERSION: Final = 2
SECTION: Final = ("telemetry", "shared_metrics")
DOCS_URL: Final = "https://hermes-agent.nousresearch.com/docs/developer-guide/relay-shared-metrics"

# The terminal's offer, `main`'s words: the title, the two answers in the order every surface shows
# them (label, opted in), and the explainer; "No thanks" is the default, so Enter never opts anyone in.
OFFER_TITLE: Final = "Help improve Hermes?"
OFFER_CHOICES: Final = (("Share with Nous", True), ("No thanks", False))
NO_THANKS: Final = 1
OFFER_DESCRIPTION: Final = (
    "Shared metrics are bounded counters: activity, outcomes, error classes (with a",
    "fixed-list reason when a memory write, compression, update or install fails),",
    "model routes, token totals, feature use, which settings differ from their defaults",
    "(by name; an on/off setting's name shows which way it is set, and one left at a",
    "value an older Hermes shipped is marked as such) and coarse machine facts. Never",
    "prompts, files, paths, error text or other setting values. Sharing sends them to",
    "Nous once a day. Apart from a one-time install note,",
    "data from before you opt in is never sent.",
    f"Details: {DOCS_URL}",
    "Change it any time: hermes setup telemetry",
)
REASK_NOTE: Final = "Asking once more: an earlier version could save \"No thanks\" before you saw this question."
ONBOARDING_LATCHES: Final = "desktop_onboarding"
_LOOPBACK: Final = frozenset({"localhost", "127.0.0.1", "::1"})


def _section(tree: Mapping[str, object]) -> Mapping[str, object]:
    telemetry = tree.get("telemetry")
    section = telemetry.get("shared_metrics") if isinstance(telemetry, Mapping) else None
    return section if isinstance(section, Mapping) else {}


@dataclass(frozen=True, slots=True)
class Consent:
    """The answer as the profile's own `config.yaml` holds it (no defaults merged)."""

    enabled: bool
    send: bool
    decided: bool
    reask: bool

    @classmethod
    def of(cls, raw: Mapping[str, object]) -> Consent:
        section = _section(raw)
        enabled = section.get("enabled") is True
        answered = "enabled" in section or "send" in section
        reask = answered and not enabled and section.get("offer_version") != OFFER_VERSION
        return cls(enabled, enabled and section.get("send") is True, answered and not reask, reask)


@dataclass(frozen=True, slots=True)
class Policy:
    """What may happen now: collect, send, and where to."""

    enabled: bool
    send: bool
    endpoint: str

    @classmethod
    def of(cls, raw: Mapping[str, object]) -> Policy:
        section = _section(raw)
        enabled = section.get("enabled") is True
        wanted = section.get("send") is True
        found = section.get("endpoint")
        endpoint = found.strip() if isinstance(found, str) and found.strip() else DEFAULT_ENDPOINT
        if wanted and not enabled:
            logger.error("telemetry.shared_metrics.send is true but telemetry.shared_metrics.enabled is false:"
                         " nothing is collected, so nothing can be sent. Enable collection or turn sending off.")
            return cls(False, False, endpoint)
        if wanted and not safe_endpoint(endpoint):
            logger.error("Refusing to send shared metrics to %r: telemetry must use https"
                         " (or a localhost http endpoint for testing).", endpoint)
            return cls(enabled, False, endpoint)
        return cls(enabled, wanted, endpoint)


def safe_endpoint(endpoint: str) -> bool:
    try:
        parsed = urlparse(endpoint)
    except ValueError:
        return False
    return parsed.scheme == "https" or (parsed.scheme == "http" and (parsed.hostname or "") in _LOOPBACK)


def write(doc: Document, enabled: bool, send: bool) -> None:
    """Set the answer on one config document: both opt-ins (sending needs collection) and the version."""
    doc.set((*SECTION, "enabled"), enabled)
    doc.set((*SECTION, "send"), enabled and send)
    doc.set((*SECTION, "offer_version"), OFFER_VERSION)


def save(config: ConfigStore, home: Path, enabled: bool, send: bool) -> Consent:
    """Write the answer into the profile's `config.yaml` now (one locked update, only these keys),
    then settle the local bookkeeping. Returns the answer as stored."""
    config.update(lambda doc: write(doc, enabled, send))
    settle(home, enabled, enabled and send)
    return Consent.of(config.user())


def settle(home: Path, enabled: bool, send: bool) -> None:
    """The bookkeeping every answer needs, whoever wrote it: the consent windows see the new send
    setting at the moment it was given, and an off answer drops the onboarding latches."""
    observe(Store(home), send)
    if not enabled:
        shutil.rmtree(home / "telemetry" / "shared_metrics" / ONBOARDING_LATCHES, ignore_errors=True)


__all__ = ["DOCS_URL", "NO_THANKS", "OFFER_CHOICES", "OFFER_DESCRIPTION", "OFFER_TITLE", "OFFER_VERSION",
           "REASK_NOTE", "SECTION", "Consent", "Policy", "safe_endpoint", "save", "settle", "write"]
