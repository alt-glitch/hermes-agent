"""``.env`` reading against the baseline's ``load_env_file`` and ``${VAR}`` resolution.

Intended differences:
- a single-quoted value is never expanded (the baseline expanded ``'${HOME}'``, so a value the
  old writer stored with ``$`` changed on the next read: ENV-ROUNDTRIP).
"""

from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes_core.config.env import EnvFile
from tests.differential.baseline import requires_baseline, run_baseline
from tests.property.test_core_config_env import env_texts, names, values

BASELINE = """
import json, sys
from pathlib import Path
import tempfile
from hermes_cli.profile_env import load_env_file
from hermes_cli import dotenv_parser
out = []
for text, env in json.load(sys.stdin):
    with tempfile.TemporaryDirectory() as tmp:
        p = Path(tmp) / ".env"
        p.write_bytes(text.encode("utf-8"))
        raw = load_env_file(p)
        resolved = dotenv_parser.load_dotenv_dict(p, lookup_env=env)
    out.append([raw, resolved])
print(json.dumps(out))
"""


@requires_baseline
@settings(max_examples=1, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.lists(st.tuples(env_texts(), st.dictionaries(names, values, max_size=3)),
                min_size=300, max_size=300))
def test_reading_matches_the_baseline(batch):
    theirs = run_baseline(BASELINE, batch)
    for (text, env), (raw, resolved) in zip(batch, theirs, strict=True):
        doc = EnvFile(text)
        assert doc.raw == raw, text
        if not any(a.literal and "${" in (a.value or "") for a in doc.assignments):
            assert doc.resolve(env) == resolved, text


OLD_WRITER = """
import json, sys
from hermes_cli.config import save_env_value, get_env_path
from hermes_cli.profile_env import load_env_file
out = []
for name, value in json.load(sys.stdin):
    try:
        save_env_value(name, value)
    except ValueError:
        out.append(None)
        continue
    path = get_env_path()
    out.append([path.read_text(encoding="utf-8"), load_env_file(path).get(name)])
print(json.dumps(out))
"""


@requires_baseline
@settings(max_examples=1, deadline=None, suppress_health_check=list(HealthCheck))
@given(st.lists(st.tuples(st.sampled_from(["HERMES_X", "MY_SETTING", "MY_API_KEY"]), values),
                min_size=200, max_size=200))
def test_files_the_old_writer_wrote_read_the_same(batch):
    for (name, value), result in zip(batch, run_baseline(OLD_WRITER, batch), strict=True):
        if result is None:
            continue
        text, theirs = result
        assert EnvFile(text).get(name) == theirs, (value, text)
