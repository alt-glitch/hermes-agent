"""Balance the Python workers without splitting or losing tests."""

import subprocess
import sys
from pathlib import Path
from statistics import median

from hypothesis import given
from hypothesis import strategies as st
from scripts.test.shards import ROOT, distribute, durations


def test_explicit_selection_cannot_report_success_without_running_tests(tmp_path: Path) -> None:
    script = ROOT / "scripts/test/shards.py"
    target = Path(__file__).resolve().relative_to(ROOT)
    command = [sys.executable, str(script), "--wrapper", "/bin/echo", "--homes", str(tmp_path)]
    for selection in ([target, "missing.py"], ["missing.py"], [tmp_path]):
        result = subprocess.run([*command, *selection], capture_output=True, text=True)
        assert result.returncode == 2 and "test" in result.stderr
        assert not (tmp_path / "RUN").exists()

    # A wrapper which exits zero without actually starting pytest must fail the run.
    result = subprocess.run([*command, target, target], capture_output=True, text=True)
    assert result.returncode == 1 and "NO RESULTS" in result.stdout
    assert (tmp_path / "shard-0.log").read_text().split().count(str(target)) == 1
    assert not (tmp_path / "shard-1.log").exists()


def test_old_shard_results_cannot_be_credited_to_a_new_checkout(tmp_path: Path) -> None:
    old = tmp_path / "shard-3.xml"
    old.write_text('<testsuite><testcase name="old"/></testsuite>')
    command = [sys.executable, str(ROOT / "scripts/test/shards.py"), "--wrapper", "/bin/echo",
               "--homes", str(tmp_path), str(Path(__file__).resolve())]
    result = subprocess.run(command, capture_output=True, text=True)
    assert result.returncode == 2 and "--homes" in result.stderr
    assert not (tmp_path / "RUN").exists() and old.exists()


def test_success_requires_a_passing_selected_case_and_no_junit_failures(tmp_path: Path) -> None:
    wrapper = tmp_path / "worker"
    wrapper.write_text(
        f"#!{sys.executable}\n"
        "from pathlib import Path\n"
        "import sys\n"
        "report = next(arg.split('=', 1)[1] for arg in sys.argv if arg.startswith('--junitxml='))\n"
        "Path(report).write_text(Path(__file__).with_suffix('.xml').read_text())\n")
    wrapper.chmod(0o700)
    command = [sys.executable, str(ROOT / "scripts/test/shards.py"), "--wrapper", str(wrapper),
               str(Path(__file__).resolve())]
    selected = '<testcase classname="tests.property.test_shards" name="test_example">'
    for name, cases, status in [
        ("other", '<testcase classname="tests.other" name="test_example"/>', 1),
        ("skips", selected + "<skipped/></testcase>", 1),
        ("failed", selected + "</testcase>" + selected + "<failure/></testcase>", 1),
        ("passed", selected + "</testcase>", 0),
    ]:
        wrapper.with_suffix(".xml").write_text(f"<testsuite>{cases}</testsuite>")
        result = subprocess.run([*command, "--homes", str(tmp_path / name)], capture_output=True, text=True)
        assert result.returncode == status, result.stdout + result.stderr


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
