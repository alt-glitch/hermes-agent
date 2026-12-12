"""Balance the Python workers without splitting or losing tests."""

from pathlib import Path
from statistics import median

from hypothesis import given
from hypothesis import strategies as st
from scripts.test.shards import ROOT, distribute, durations


def test_durations_group_by_module_and_ignore_retired_tests(tmp_path: Path) -> None:
    module = ROOT / "tests" / "unit" / "test_parser.py"
    (tmp_path / "shard-1.xml").write_text(
        '<testsuite><testcase classname="tests.unit.test_parser" time=".5"/>'
        '<testcase classname="tests.unit.test_parser.TestInputs" time="3.5"/>'
        '<testcase classname="tests.unit.test_other" time="100"/></testsuite>')
    assert durations({module}, tmp_path) == {module: 4}


@given(st.lists(st.integers(0, 1000), min_size=1, max_size=100), st.integers(1, 16))
def test_every_file_runs_once_and_no_worker_can_lag_by_more_than_one_file(times: list[int], jobs: int) -> None:
    weights = {Path(str(index)): float(t) for index, t in enumerate(times)}
    files = {*weights, Path("new")}
    shards = distribute(files, jobs, weights)
    assert sorted(p for shard in shards for p in shard) == sorted(files)
    assert len(shards) == jobs
    default = median(times)

    loads = [sum(weights.get(f, default) for f in shard) for shard in shards]
    assert max(loads) - min(loads) <= max(times)


def test_long_comparisons_are_separated_even_if_the_files_are_small() -> None:
    weights = {Path(f"test_{i}.py"): t for i, t in enumerate([12.0, 8.0, 5.0, 3.0, 2.0])}
    shards = distribute(set(weights), 2, weights)
    assert [sum(weights[p] for p in shard) for shard in shards] == [15, 15]
