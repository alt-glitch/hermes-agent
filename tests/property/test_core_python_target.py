"""`hermes.core.proc.python_target` against the interpreter itself.

`hermes sessions prune` and `hermes profile` decide whether a running process may hold a home's files by reading
its command line: `python [options] (-c code | -m module | script | -) args`. If the reading stops in the wrong
place, a running Hermes (`python -X dev -m hermes_cli.main`, `python -IBc "from hermes.cli import ..."`) is not
recognised and the prune goes ahead under it. The oracle is CPython: each generated command line is run, and what
the interpreter actually executed (the inline code, the module, the script) must be what `python_target` names,
at the argument it points to.
"""

import json
import subprocess
import sys
from pathlib import Path

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core.proc import python_target

REPORT = "import sys, json; print(json.dumps(['inline', sys.argv[0]]))"
MODULE = "zz_python_target_probe"
MODULE_SOURCE = "import sys, json\nprint(json.dumps(['module', __spec__.name]))\n"
SCRIPT_SOURCE = "import sys, json\nprint(json.dumps(['script', sys.argv[0]]))\n"

# Options that take no value, and options whose value may be glued (-Wd) or separate (-W d).
FLAGS = ["-B", "-u", "-O", "-OO", "-q", "-b", "-s", "-E", "-P"]
VALUED = [("-W", "ignore"), ("-X", "dev"), ("-X", "utf8"), ("--check-hash-based-pycs", "never")]


@st.composite
def command_lines(draw: st.DrawFn, script: Path) -> list[str]:
    options: list[str] = []
    for _ in range(draw(st.integers(0, 4))):
        if draw(st.booleans()):
            options.append(draw(st.sampled_from(FLAGS)))
        else:
            name, value = draw(st.sampled_from(VALUED))
            glued = name != "--check-hash-based-pycs" and draw(st.booleans())
            options += [name + value] if glued else [name, value]
    target = draw(st.sampled_from(["inline", "inline-glued", "module", "module-glued", "script", "dashdash"]))
    if target == "inline":
        tail = ["-c", REPORT]
    elif target == "inline-glued":
        tail = ["-Bc" + REPORT]
    elif target == "module":
        tail = ["-m", MODULE]
    elif target == "module-glued":
        tail = ["-um" + MODULE]
    elif target == "script":
        tail = [str(script)]
    else:
        tail = ["--", str(script)]
    rest = draw(st.lists(st.sampled_from(["-m", "-c", "x", "--", "-W", "gateway"]), max_size=3))
    return [sys.executable, *options, *tail, *rest]


def ran(argv: list[str], folder: Path) -> tuple[str, str]:
    """What CPython executed for *argv*: the probe it ran reports its kind and its argv[0] or module name."""
    done = subprocess.run(argv, cwd=folder, capture_output=True, text=True, timeout=60, check=False,
                          env={"PATH": "/usr/bin:/bin", "PYTHONPATH": str(folder)})
    assert done.returncode == 0, (argv, done.stderr)
    kind, value = json.loads(done.stdout.strip().splitlines()[-1])
    return kind, value


@settings(max_examples=120, deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])
@given(data=st.data())
def test_the_target_is_what_the_interpreter_runs(tmp_path: Path, data: st.DataObject) -> None:
    script = tmp_path / "probe_script.py"
    script.write_text(SCRIPT_SOURCE)
    (tmp_path / f"{MODULE}.py").write_text(MODULE_SOURCE)
    argv = data.draw(command_lines(script))
    kind, value = ran(argv, tmp_path)
    target = python_target(argv)
    assert target is not None, argv
    assert target.kind == kind, (argv, target)
    if kind in ("inline", "module"):
        # the index names the option itself (`-c`, or a glued `-Bc<code>`), the value is glued to it or follows it
        named, option = (REPORT, "c") if kind == "inline" else (MODULE, "m")
        assert target.value == named and (kind == "inline" or value == MODULE), (argv, target)
        token = argv[target.index]
        assert token.startswith("-") and option in token, (argv, target)
        assert token.endswith(named) or argv[target.index + 1] == named, (argv, target)
    else:
        assert target.value == value == str(script) == argv[target.index], (argv, target)


def test_no_target_when_the_options_never_name_one() -> None:
    """`python -B -W ignore` (an interactive interpreter) runs nothing a prune must wait for."""
    assert python_target([sys.executable, "-B", "-W", "ignore"]) is None
    assert python_target([sys.executable, "--"]) is None
