"""A rotated Vertex service-account file is read again (`main` 56a2623316, 913b910434).

A long-lived process (the desktop's server, the gateway) builds Vertex credentials once per key file. When the
user rotates the key in place, the file's size and times can stay the same (a key of the same shape, a copy that
keeps its stamps); `main` keyed its cache by the file's stat signature and kept sending the old identity. Here the
credentials are kept per file content, so the next request reads the new key: its project names the endpoint.
"""

import json
import os
from pathlib import Path

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from hermes.model.vertex_auth import endpoint_url

PEM = rsa.generate_private_key(public_exponent=65537, key_size=2048).private_bytes(
    serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()).decode()


def _write(path: Path, project: str) -> None:
    path.write_text(json.dumps({
        "type": "service_account", "project_id": project, "private_key_id": "k1", "private_key": PEM,
        "client_email": "runner@example.iam.gserviceaccount.com", "client_id": "1",
        "token_uri": "https://oauth2.googleapis.com/token"}))


def test_a_key_rotated_in_place_with_the_same_size_and_times_is_used_next(tmp_path: Path) -> None:
    key = tmp_path / "service-account.json"
    _write(key, "project-aaaa")
    environ = {"VERTEX_CREDENTIALS_PATH": str(key), "HOME": str(tmp_path)}
    assert "/projects/project-aaaa/" in endpoint_url(environ)
    before = key.stat()
    _write(key, "project-bbbb")
    os.utime(key, ns=(before.st_atime_ns, before.st_mtime_ns))
    after = key.stat()
    assert (after.st_size, after.st_mtime_ns) == (before.st_size, before.st_mtime_ns)
    assert "/projects/project-bbbb/" in endpoint_url(environ)
