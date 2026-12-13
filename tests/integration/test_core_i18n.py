"""The `hermes` command's strings in the user's language (`hermes.core.i18n`), with the repository's catalogs and a
profile's own overlay: `HERMES_LANGUAGE` over `display.language` over English; an alias or a regional tag names the
catalog it means; the profile's overlay wins over the shipped text, English fills a missing key, the bare key is
the last resort; fields that do not fit the text leave it unformatted."""

from pathlib import Path

from hermes.core.i18n import DEFAULT, LOCALES, Strings, language_id

KEY = "cli.session.history_empty"


def test_the_language_is_the_environment_then_the_config_then_english(tmp_path: Path) -> None:
    shipped = sorted(p.stem for p in LOCALES.glob("*.yaml"))
    assert "en" in shipped and "de" in shipped
    assert Strings.for_profile(tmp_path, {}, {}).language == DEFAULT
    assert Strings.for_profile(tmp_path, {"display": {"language": "German"}}, {}).language == "de"
    assert Strings.for_profile(tmp_path, {"display": {"language": "de"}}, {"HERMES_LANGUAGE": "pt-BR"}).language == "pt"
    assert Strings.for_profile(tmp_path, {"display": "not a section"}, {"HERMES_LANGUAGE": "klingon"}).language == "en"
    assert language_id("zh_TW") == "zh-hant" and language_id("fr-CA") == "fr" and language_id("  ") is None
    assert language_id(3) is None and language_id("xx-yy") is None


def test_a_profiles_overlay_wins_english_fills_in_and_the_key_is_the_last_resort(tmp_path: Path) -> None:
    (tmp_path / "locales").mkdir()
    (tmp_path / "locales" / "xx.yaml").write_text("cli:\n  greet: 'Hallo {name}'\n  odd: 'a {missing} b'\n")
    assert language_id("xx", tmp_path) == "xx" and language_id("xx") is None
    t = Strings("xx", tmp_path)
    assert t("cli.greet", name="Ana") == "Hallo Ana"
    assert t("cli.odd", name="Ana") == "a {missing} b"             # fields that do not fit: the text as it is
    assert t(KEY) == Strings()(KEY) != KEY                         # English fills a key the overlay lacks
    assert t("no.such.key") == "no.such.key" and t.get("no.such.key") is None
    (tmp_path / "locales" / "de.yaml").write_text(f"{KEY.replace('.', chr(10) + '  ', 1)}: not valid: [yaml\n")
    assert Strings("de", tmp_path)(KEY) == Strings("de")(KEY)      # a broken overlay is no overlay
