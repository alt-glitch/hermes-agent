"""Publication and file identity while a connector call overlaps another local operation."""

import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Barrier
from types import SimpleNamespace

import pytest
from tests.integration.test_tools_connectors import Script

from hermes.core.media_delivery import Policy
from hermes.model import Stop
from hermes.model.cancel import Cancelled
from hermes.tools.connectors import files
from hermes.tools.connectors.gateway import Failure


@pytest.mark.parametrize("replace", [False, True])
def test_changed_file_is_not_uploaded_after_preflight(tmp_path: Path, replace: bool) -> None:
    ctx = Script(tmp_path).ctx
    report = tmp_path / "report.pdf"
    report.write_bytes(b"before")
    selected = files._File.inspect(str(report), ctx, Policy())
    if replace:
        replacement = tmp_path / "replacement.pdf"
        replacement.write_bytes(b"second")
        replacement.replace(report)
    else:
        report.write_bytes(b"second")
        os.utime(report, (100, 100))
    with pytest.raises(Failure) as refused:
        selected.read()
    assert refused.value.code == "FILE_NOT_ALLOWED"


def test_concurrent_results_reserve_distinct_names_and_keep_prior_files(tmp_path: Path,
                                                                      monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Script(tmp_path).ctx
    monkeypatch.setattr(files, "time", SimpleNamespace(strftime=lambda *_: "20260101", gmtime=lambda: None))
    previous = files._publish(ctx, "same.pdf", b"kept")
    start = Barrier(4)

    def publish(n: int) -> Path:
        start.wait(timeout=10)
        return files._publish(ctx, "same.pdf", bytes([n]))

    with ThreadPoolExecutor(max_workers=4) as pool:
        outputs = list(pool.map(publish, range(4)))
    expected = {previous, *outputs}
    assert len(expected) == 5
    assert previous.read_bytes() == b"kept"
    assert [path.read_bytes() for path in outputs] == [bytes([n]) for n in range(4)]
    assert set(previous.parent.iterdir()) == expected


def test_cancellation_never_publishes_a_partial_or_blocks_recovery(tmp_path: Path,
                                                                   monkeypatch: pytest.MonkeyPatch) -> None:
    ctx = Script(tmp_path).ctx
    check = ctx.cancel.check

    def interrupt() -> None:
        if list((ctx.home / "downloads/connectors").glob(".partial-*")):
            ctx.cancel.set(Stop("cancelled before publication"))
        check()

    monkeypatch.setattr(ctx.cancel, "check", interrupt)
    with pytest.raises(Cancelled, match="before publication"):
        files._publish(ctx, "same.pdf", b"old")
    resumed = Script(tmp_path).ctx
    recovered = files._publish(resumed, "same.pdf", b"new")
    assert list(recovered.parent.iterdir()) == [recovered] and recovered.read_bytes() == b"new"
