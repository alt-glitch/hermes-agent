"""Secret redaction against `main`'s `redact_sensitive_text`, on every credential shape it knows.

Redaction stands between a secret and every model, store, chat and log, so a shape `main` masks and this
build does not is a leak, and one this build masks that `main` leaves alone is a corrupted command or file.
Each template below is a place a credential turns up in real text (a registry login, a database or cloud
connection string, a cookie, a webhook URL, a private key block in its PGP, PuTTY, age and kubeconfig forms,
a form body, a labelled field, a JSON header, an INI file, a CLI flag), plus its look-alikes that hold no
secret (a `${VAR}` reference, a placeholder, a port flag); the secret in each is drawn fresh. The output must
be `main`'s, byte for byte, but for one deliberate difference: `main`'s assignment rule writes `key = value`
back as `key=***`, dropping the spaces, where this build changes only the secret's own span (the
REDACT-CORRUPTION property in tests/property/test_core_redact.py); spaces around `=` are not compared.
"""

import base64
import re
import string

from baseline import requires_baseline, run_baseline
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from hermes.core.redact import Redactor

pytestmark = requires_baseline

_MAIN = """
import json, sys
from agent.redact import redact_sensitive_text
print(json.dumps([redact_sensitive_text(text) for text in json.load(sys.stdin)]))
"""

_TEMPLATES = (
    "docker login -u bob -p {S} registry.example.com", "podman login --password {S} quay.io",
    "echo hi && docker login --username bob --password {S}", "mysql -u root -p{S} appdb", "mysql --password={S} -h db",
    "sshpass -p {S} ssh me@host", "psql --password {S}", "--client-secret {S}", "--token={S}",
    "aws configure set aws_secret_access_key {S}", "kubectl create secret generic x --from-literal=password={S}",
    "DefaultEndpointsProtocol=https;AccountName=acct;AccountKey={S}==;EndpointSuffix=core.windows.net",
    "Endpoint=sb://ns.servicebus.windows.net/;SharedAccessKeyName=root;SharedAccessKey={S}=",
    "Server=tcp:x.database.windows.net;Database=d;User ID=u;Password={S};", 'Server=x;Password="{S};x";Database=d',
    "host=db user=u password='{S}' dbname=x", "host=db password={S} port=5432", "Driver={ODBC Driver};Uid=u;Pwd={{S}};",
    "Cookie: session={S}; theme=dark", "Set-Cookie: sid={S}; Path=/; HttpOnly", "cookie: theme=dark; lang=en",
    "postgres://user:{S}@db.example.com:5432/app", "postgresql://db.example.com/app?user=u&password={S}",
    "jdbc:mysql://h/db?user=u&password={S}&ssl=true", "mongodb://h/db?authSource=admin;password={S};x=1",
    "DATABASE_URL=postgres://u:{S}@h/d", "redis://:{S}@cache:6379/0", "ftp://anonymous:{S}@ftp.example.com/",
    "git clone https://oauth2:{S}@gitlab.com/x/y.git", "smb://user:{S}@nas/share",
    "https://hooks.slack.com/services/T0000/B0000/{S}", "https://discord.com/api/webhooks/123456789012345678/{S}",
    "https://x.example.com/webapp/launch#hermes-session={S}", "url: https://api.example.com/v1?token={S}&x=1",
    "curl -u admin:{S} https://x.example.com", "grant_type=password&username=bob&password={S}&client_id=x",
    "client_secret={S}&code=abc&grant_type=authorization_code",
    "Password field: {S}", "password: {S}", "API key: {S}", "Your token is: {S}",
    '{"headers": {"Authorization": "Bearer {S}"}}', '{"api_key": "{S}", "model": "x"}', "{'password': '{S}'}",
    "export API_TOKEN={S}", 'secret_key = "{S}"', "[default]\naws_secret_access_key = {S}\nregion = us-east-1",
    "X-Api-Key: {S}", "Proxy-Authorization: Bearer {S}", "config:\n  db:\n    password: {S}\n    host: x",
    "password: ${DB_PASSWORD}", "password=<your-password>", "docker run -p 8080:80 nginx", "PASSWORD=$(cat /run/x)",
    "token: {{ secrets.TOKEN }}", "password: changeme", "Pwd=;Uid=x", "api_key: null",
)

_ALNUM = string.ascii_letters + string.digits
# A body led by mixed character classes never reads as a word slug (`sk-learn-extra`).
_secret = st.text(_ALNUM, min_size=16, max_size=44).map(lambda body: "Qz7x" + body)
_blob = st.binary(min_size=48, max_size=160).map(lambda raw: base64.b64encode(raw).decode())


def _key_blocks(blob: str, upper: str) -> list[str]:
    pem = f"-----BEGIN RSA PRIVATE KEY-----\n{blob}\n-----END RSA PRIVATE KEY-----\n"
    return [
        f"-----BEGIN PGP PRIVATE KEY BLOCK-----\n\n{blob}\n=abcd\n-----END PGP PRIVATE KEY BLOCK-----",
        "client-key-data: " + base64.b64encode(pem.encode()).decode(),
        "PuTTY-User-Key-File-3: ssh-ed25519\nEncryption: none\nComment: me\nPublic-Lines: 2\nAAAAC3NzaC1lZDI1\n"
        f"AAAAexample\nPrivate-Lines: 1\n{blob}\nPrivate-MAC: {'ab' * 32}",
        f"AGE-SECRET-KEY-1{upper}",
        "Authorization: Basic " + base64.b64encode(f"user:{upper[:20]}".encode()).decode(),
    ]


def _spacing(text: str) -> str:
    return re.sub(r"[ \t]*=[ \t]*", "=", text)


@given(secrets=st.lists(_secret, min_size=len(_TEMPLATES), max_size=len(_TEMPLATES)), blob=_blob,
       upper=st.text(string.ascii_uppercase + string.digits, min_size=58, max_size=58))
@settings(max_examples=6, deadline=None, derandomize=True,
          suppress_health_check=[HealthCheck.too_slow, HealthCheck.data_too_large])
def test_every_credential_shape_is_masked_as_main_masks_it(secrets, blob, upper):
    texts = [template.replace("{S}", secret) for template, secret in zip(_TEMPLATES, secrets, strict=True)]
    texts += _key_blocks(blob, upper)
    theirs = run_baseline(_MAIN, texts)
    redactor = Redactor()
    ours = [str(redactor.redact(text)) for text in texts]
    assert [(t, _spacing(o)) for t, o in zip(texts, ours, strict=True)] == \
        [(t, _spacing(m)) for t, m in zip(texts, theirs, strict=True)]
