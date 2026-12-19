"""The first-contact offer is made once per profile, however many first contacts arrive at once (`main` dbcbdec361:
two first DMs read "not offered" before either wrote the latch, and both got the offer). Real config.yaml files.
"""

import threading
from pathlib import Path

from ruamel.yaml import YAML

from hermes.gateway.inbound.first_contact import PLAIN_INTRO, PROFILE_BUILD_OFFER, FirstContact

CONTACTS = 8


def test_concurrent_first_contacts_get_the_offer_once(tmp_path: Path) -> None:
    (tmp_path / "config.yaml").write_text("model:\n  default: fake-model\n", encoding="utf-8")
    first = FirstContact(tmp_path)
    gate = threading.Barrier(CONTACTS)
    notes: list[str] = []

    def contact() -> None:
        gate.wait(timeout=30)
        notes.append(first.note())

    threads = [threading.Thread(target=contact) for _ in range(CONTACTS)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)
    assert sorted(notes) == sorted([PROFILE_BUILD_OFFER] + [PLAIN_INTRO] * (CONTACTS - 1))
    tree = YAML(typ="safe").load((tmp_path / "config.yaml").read_text(encoding="utf-8"))
    assert tree == {"model": {"default": "fake-model"}, "onboarding": {"seen": {"profile_build_offered": True}}}


def test_an_unreadable_config_gets_the_offer_and_is_left_alone(tmp_path: Path) -> None:
    """`main` reads a config.yaml that does not parse as empty (the offer) and its latch cannot write it."""
    broken = "model: [unclosed\n"
    (tmp_path / "config.yaml").write_text(broken, encoding="utf-8")
    first = FirstContact(tmp_path)
    assert first.note() == PROFILE_BUILD_OFFER
    assert first.note() == PROFILE_BUILD_OFFER
    assert (tmp_path / "config.yaml").read_text(encoding="utf-8") == broken
