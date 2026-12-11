"""TLS trust: the machine's certificate store, through `truststore`, as `main` trusts it.

The platform verifier decides whether a chain is valid (CryptoAPI on Windows, Security.framework on macOS,
OpenSSL's store on Linux), so a corporate proxy's root or an internal CA installed on the machine verifies
with no configuration. `install()` puts it under every default `ssl.SSLContext` of the process, for the
libraries that build their own (aiohttp, the platform SDKs); `context()` is the one place a client of ours
gets a context. Only an explicit statement about one endpoint replaces that trust: a CA bundle given for it
(`ssl_ca_cert`), or `verify=False`. An exported `SSL_CERT_FILE` is trusted on top of the store.
"""

import logging
import os
import ssl
from collections.abc import Mapping
from functools import cache

import truststore
from truststore._ssl_constants import _original_SSLContext

log = logging.getLogger("hermes.core.tls")


def install() -> bool:
    """Point every default `ssl.SSLContext` of this process at the OS store; idempotent. False when
    truststore cannot load here: TLS then uses OpenSSL's own paths, which miss roots only the OS trusts."""
    return _installed()


def reset() -> None:
    """Forget whether `install` ran (a test that took the injection back out)."""
    _installed.cache_clear()


@cache
def _installed() -> bool:
    try:
        truststore.inject_into_ssl()
    except Exception as error:  # an unsupported platform or a stripped install: TLS still works, with less trust
        log.warning("truststore unavailable (%s); using OpenSSL's default trust paths. Certificates trusted only "
                    "by the OS store, a corporate root for instance, will not verify.", error)
        return False
    return True


def context(environ: Mapping[str, str], *, verify: bool = True, ca_bundle: str | None = None,
            client_cert: tuple[str, ...] = ()) -> ssl.SSLContext:
    """The client context for one endpoint. *ca_bundle* (an existing file) is trusted instead of the store;
    a missing one is named in the log and the store is used. *client_cert* is `(cert[, key[, password]])`
    for mutual TLS; such a context is never shared. Contexts without one are shared, so pools can reuse them."""
    install()
    if not verify:
        return _insecure()
    bundle = _existing(ca_bundle, "ssl_ca_cert")
    union = None if bundle else _existing(environ.get("SSL_CERT_FILE", "").strip() or None, None)
    if not client_cert:
        return _shared(bundle, union)
    built = _build(bundle, union)
    cert, *rest = client_cert
    built.load_cert_chain(cert, rest[0] if rest else None, rest[1] if len(rest) > 1 else None)
    return built


def insecure_warning(what: str) -> None:
    """The one line a caller logs when it turns verification off for *what*."""
    log.warning("TLS certificate verification DISABLED for %s: meant for local development only, unsafe on any "
                "network you do not fully control.", what)


def _existing(path: str | None, setting: str | None) -> str | None:
    if not path:
        return None
    resolved = os.path.realpath(os.path.expanduser(path))
    if os.path.isfile(resolved):
        return resolved
    if setting:
        log.warning("%s path does not exist: %s; using the OS trust store instead", setting, path)
    return None


@cache
def _shared(bundle: str | None, union: str | None) -> ssl.SSLContext:
    return _build(bundle, union)


@cache
def _insecure() -> ssl.SSLContext:
    # The current class: the stdlib one's setters recurse once truststore holds its name.
    built = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    built.check_hostname = False
    built.verify_mode = ssl.CERT_NONE
    return built


def _build(bundle: str | None, union: str | None) -> ssl.SSLContext:
    if bundle:
        # Replacing the store needs the stdlib class: truststore's falls back to the OS verifier when the
        # bundle rejects a chain.
        built = _stdlib_class()(ssl.PROTOCOL_TLS_CLIENT)
        built.load_verify_locations(cafile=bundle)
        return built
    built = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)  # truststore's class once installed
    if not _installed():
        built.load_default_certs()
    if union:
        built.load_verify_locations(cafile=union)
    return built


def _stdlib_class() -> type[ssl.SSLContext]:
    """The stdlib `SSLContext`, also after `install()` replaced the name. truststore keeps it only under a
    private name; its pin in pyproject.toml is exact for this reason, as in `main`."""
    if ssl.SSLContext.__module__ == "ssl":
        return ssl.SSLContext
    return _original_SSLContext
