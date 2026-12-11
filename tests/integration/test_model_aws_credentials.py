"""Bedrock credentials come from botocore's chain for the profile the environment names, as in `main`.

The hand-written resolver this replaced read keys from the shared files only and refused SSO,
`credential_process` and assume-role profiles; a `credential_process` profile is the case shown here (it runs
a local command, no network). The process's own AWS keys never stand in for the given environment's.
"""

import json
import sys
from pathlib import Path

import pytest

from hermes.model import ModelError
from hermes.model.aws_auth import Bearer, credentials


def _home(tmp_path: Path, config: str) -> dict[str, str]:
    (tmp_path / "config").write_text(config, encoding="utf-8")
    return {"AWS_CONFIG_FILE": str(tmp_path / "config"), "AWS_SHARED_CREDENTIALS_FILE": str(tmp_path / "none"),
            "HOME": str(tmp_path)}


def test_a_credential_process_profile_signs(tmp_path: Path) -> None:
    out = json.dumps({"Version": 1, "AccessKeyId": "AKIDPROCESS", "SecretAccessKey": "s3cr3t",
                      "SessionToken": "tok"})
    script = tmp_path / "creds.py"
    script.write_text(f"print({out!r})\n", encoding="utf-8")
    environ = _home(tmp_path, f"[profile work]\ncredential_process = {sys.executable} {script}\n")
    found = credentials({**environ, "AWS_PROFILE": "work"})
    assert not isinstance(found, Bearer)
    assert (found.access_key, found.secret_key, found.token) == ("AKIDPROCESS", "s3cr3t", "tok")


def test_keys_in_the_environment_win_and_a_bedrock_key_outranks_them(tmp_path: Path) -> None:
    environ = {**_home(tmp_path, ""), "AWS_ACCESS_KEY_ID": "AKIDENV", "AWS_SECRET_ACCESS_KEY": "x"}
    found = credentials(environ)
    assert not isinstance(found, Bearer) and found.access_key == "AKIDENV"
    assert credentials({**environ, "AWS_BEARER_TOKEN_BEDROCK": "abk"}) == Bearer("abk")


def test_no_credentials_is_an_auth_error_not_the_process_keys(tmp_path: Path,
                                                              monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDPROCESSENV")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "y")
    monkeypatch.setenv("AWS_EC2_METADATA_DISABLED", "true")
    monkeypatch.delenv("AWS_PROFILE", raising=False)
    for environ in (_home(tmp_path, ""), {**_home(tmp_path, ""), "AWS_PROFILE": "absent-profile-xyz"}):
        with pytest.raises(ModelError) as raised:
            credentials(environ)
        assert raised.value.classified.status == 401
