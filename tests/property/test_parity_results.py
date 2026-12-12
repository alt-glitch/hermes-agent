"""A comparison needs a result for that test in this run."""

from pathlib import Path

import pytest
from scripts.parity.results import Outcome, Results

ROOT = Path(__file__).resolve().parents[2]
RATCHET = "tests/integration/test_parity_ratchet.py::test_the_parity_ratchet_holds"


def test_stamped_shards_require_xml_even_with_a_log_that_looks_complete(tmp_path: Path) -> None:
    (tmp_path / "RUN").write_text("HEAD\n")
    (tmp_path / "shard-0.log").write_text(f"PASSED {RATCHET}\n=== 1 passed in 0.1s ===\n")
    assert Results.load(tmp_path, ROOT).outcome(ROOT, RATCHET) is Outcome.NOT_RUN


@pytest.mark.parametrize("log", [
    "",
    "=== 1 passed in 0.1s ===",
    "PASSED tests/integration/test_parity_ratchet.py::test_something_else",
    "tests/integration/test_parity_ratchet.py . [100%]",
])
def test_plain_transcript_cannot_prove_an_unreported_test(tmp_path: Path, log: str) -> None:
    transcript = tmp_path / "pytest.log"
    transcript.write_text(log)
    assert Results.load(transcript, ROOT).outcome(ROOT, RATCHET) is Outcome.NOT_RUN


@pytest.mark.parametrize("line", [f"PASSED {RATCHET}", f"{RATCHET} PASSED    [100%]"])
def test_plain_transcript_can_prove_a_named_pass(tmp_path: Path, line: str) -> None:
    transcript = tmp_path / "pytest.log"
    transcript.write_text(line)
    assert Results.load(transcript, ROOT).outcome(ROOT, RATCHET) is Outcome.PASSED
    transcript.write_text(f"{line}\nFAILED {RATCHET} - AssertionError\n")
    assert Results.load(transcript, ROOT).outcome(ROOT, RATCHET) is Outcome.FAILED


def test_xml_distinguishes_skipped_passed_and_absent_parameters(tmp_path: Path) -> None:
    (tmp_path / "test_jobs.py").write_text("def test_job(): pass\n")
    (tmp_path / "shard-0.xml").write_text(
        '<testsuite><testcase classname="test_jobs" name="test_job[a]"><skipped/></testcase>'
        '<testcase classname="test_jobs" name="test_job[b]"/></testsuite>')
    results = Results.load(tmp_path, tmp_path)
    assert results.outcome(tmp_path, "test_jobs.py::test_job[a]") is Outcome.SKIPPED
    assert results.outcome(tmp_path, "test_jobs.py::test_job[b]") is Outcome.PASSED
    assert results.outcome(tmp_path, "test_jobs.py::test_job[c]") is Outcome.NOT_RUN
