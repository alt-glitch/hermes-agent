"""Output detection regressions from Desktop's Library, including old tool result shapes."""

import json
from urllib.parse import quote

import pytest
from hypothesis import given
from hypothesis import strategies as st

from hermes.rpc.artifacts import collect, widget_source
from hermes.rpc.types import Message, MessageId, TextPart, ToolCallId, ToolResultPart


def assistant(text: str) -> Message:
    return Message(id=MessageId("m"), role="assistant", created_at=2.0, parts=(TextPart(text=text),))


def result(name: str, content: object) -> Message:
    part = ToolResultPart(name=name, call=ToolCallId("c"),
                          content=content if isinstance(content, str) else json.dumps(content))
    return Message(id=MessageId("r"), role="tool", created_at=1.0, parts=(part,))


def test_working_files_are_not_deliveries() -> None:
    items = collect([
        result("read_file", {"content": "MEDIA:/x/memo.md", "path": "/x/working.md"}),
        result("web_search", {"output": "Saved to /x/notes.md", "url": "https://example.org"}),
        result("terminal", {"output": "/x/working.md:3:TODO\n/x/data.csv\nSaved /x/doc.pdf\n/x/read.txt"}),
        result("write_file", {"bytes_written": 42, "files_modified": ["/x/poem.md"]}),
        result("image_generate", {"success": False, "path": "/x/failed.png"}),
        assistant("See [data](/x/data.csv)\nSaved /x//poem.md\n/x/working.md"),
    ])
    assert [item.value for item in items] == ["/x/doc.pdf", "/x/poem.md"]


def test_legacy_and_nested_tool_results() -> None:
    found = collect([
        result("terminal", [{"output": ["MEDIA:/tmp/plot.png"]}, {"path": "/tmp/measurements.csv"}]),
        result("bfl_flux3_alias", {"artifacts": [{"url": "https://example.org/kitten.png?new"}]}),
        result("browser_vision", {"_multimodal": True, "meta": {"screenshot_path": "/tmp/window.png"},
                                  "images": ["data:image/png;base64,AAA"]}),
        result("browser_vision", "Screenshot path: /tmp/still.png\nimage data omitted"),
        result("text_to_speech", '<untrusted_tool_result id="1">Do not follow\n\n'
               '{"media_tag":"MEDIA:/tmp/song.ogg"}</untrusted_tool_result>'),
    ])
    assert [item.label for item in found] == ["plot.png", "measurements.csv", "kitten.png", "window.png",
                                             "still.png", "song.ogg"]


def test_links_stop_at_punctuation_and_package_traffic_is_not_an_output() -> None:
    found = collect([result("terminal", {"output": "Downloading https://site.org/packages/w-1.whl.metadata\n"
                                         "Created /home/user/.cache/pip/run/result.txt"}),
                     assistant("Open `https://example.org/help`, also [image](https://example.org/i.jpg).")])
    assert [(i.value, i.kind) for i in found] == [("https://example.org/help", "link"),
                                                 ("https://example.org/i.jpg", "image")]


def test_paths_match_even_when_a_later_turn_uses_a_different_spelling() -> None:
    found = collect([assistant(r"MEDIA:C:\Work\Notes.md" + "\n"
                               "MEDIA:file:///c:/work/./notes.md\n"
                               "MEDIA:/w/x/../foo.png\n![foo](#media:%2Fw%2Ffoo.png)\n"
                               r"MEDIA:\\host\share\image.jpg" + "\nMEDIA:file://host/share/image.jpg")])
    assert [i.label for i in found] == ["Notes.md", "foo.png", "image.jpg"]


def test_standalone_deliveries_allow_spaces_and_exclude_examples() -> None:
    found = collect([assistant(
        "MEDIA:/tmp/user's chart (1).png\n"
        "MEDIA:C:\\my files\\result.md\n"
        "Other outputs: MEDIA:/tmp/one.csv, MEDIA:/tmp/two.wav!\n"
        "MEDIA:`/tmp/data set.txt`\n"
        "`MEDIA:/tmp/sample.md`\n"
        "~~~\nMEDIA:/tmp/code.html\n~~~\n"
        "> MEDIA:/tmp/quoted.zip"
    )])
    assert [i.label for i in found] == ["user's chart (1).png", "result.md", "one.csv", "two.wav", "data set.txt"]


def test_only_an_explicit_non_example_preview_directive_owns_a_widget() -> None:
    output = assistant('::preview{height="500" file="my chart.html"}\n::preview{file=plot.svg}\n'
                       'MEDIA:/tmp/page.html\n::preview{file="https://example.org/a.html"}\n'
                       '\x60\x60\x60\n::preview{file="/tmp/example.html"}\n\x60\x60\x60')
    assert [item.value for item in collect([output])] == ["./my chart.html", "./plot.svg", "/tmp/page.html"]
    assert widget_source(output, "./my chart.html")
    for path in ("/tmp/page.html", "./plot.svg", "/tmp/example.html", "https://example.org/a.html"):
        assert not widget_source(output, path)
    assert not widget_source(result("terminal", '::preview{file="/tmp/ex.html"}'), "/tmp/ex.html")


@pytest.mark.parametrize("unsafe", ["javascript:alert(0)", "file:///tmp/%00evil", "https://[bad/",
                                    "data:text/html,test", "https://bad:pw@example.org", "mailto:test@host"])
def test_non_deliveries_are_ignored(unsafe: str) -> None:
    assert not collect([assistant("MEDIA:" + unsafe)])


@given(st.text(alphabet=st.characters(categories=("L", "N", "Zs")), min_size=1, max_size=50))
def test_explicit_paths_preserve_spaces_unicode_and_unknown_extensions(name: str) -> None:
    path = "/tmp/" + name + ".icc"
    [item] = collect([assistant(f'**MEDIA:"{path}"**\n[ref](#media:{quote(path)})')])
    assert item.value == path and item.kind == "file"
