"""Whose certificates kcoder trusts when it calls out over HTTPS (the phone relay, the
readings in the header, the business services).

One list is not enough on real computers:

- the python.org Python on a Mac ships an empty trust store, so the system list alone fails
  ("unable to get local issuer certificate");
- certifi's bundle alone fails on a computer whose antivirus or office network inspects
  HTTPS: it re-signs every site with its own root, which the computer trusts (it is in the
  system store) and certifi has never heard of. Browsers work there, and kcoder said
  "relay unreachable".

So the context trusts both: the system's own store (the Windows certificate store, OpenSSL's
paths elsewhere, and SSL_CERT_FILE / SSL_CERT_DIR when the owner sets them), certifi's
bundle, and on a Mac the roots an administrator added to the System keychain.
"""
from __future__ import annotations

import ssl
import subprocess
import sys
import threading

_lock = threading.Lock()
_ctx: ssl.SSLContext | None = None
SYSTEM_KEYCHAIN = "/Library/Keychains/System.keychain"


def _mac_added_roots() -> str:
    """The certificates in the Mac's System keychain, as PEM: where a security product or an
    office puts the root it signs with. Empty when it cannot be read."""
    try:
        r = subprocess.run(["/usr/bin/security", "find-certificate", "-a", "-p", SYSTEM_KEYCHAIN],
                           capture_output=True, text=True, timeout=8)
        return r.stdout if r.returncode == 0 and "BEGIN CERTIFICATE" in r.stdout else ""
    except Exception:  # noqa: BLE001
        return ""


def build() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi  # noqa: PLC0415
        ctx.load_verify_locations(cafile=certifi.where())
    except Exception:  # noqa: BLE001
        pass
    if sys.platform == "darwin":
        pem = _mac_added_roots()
        if pem:
            try:
                ctx.load_verify_locations(cadata=pem)
            except Exception:  # noqa: BLE001
                pass
    return ctx


def context() -> ssl.SSLContext:
    """The shared context (built once per process: reading the keychain takes a moment)."""
    global _ctx
    with _lock:
        if _ctx is None:
            _ctx = build()
        return _ctx


def is_cert_error(exc: object) -> bool:
    return "CERTIFICATE_VERIFY_FAILED" in str(exc) or "certificate verify failed" in str(exc)


HINT = ("this computer does not trust the certificate it was shown. That usually means an antivirus or an office "
        "network is inspecting secure connections. Turn off HTTPS scanning for kcoder, or point SSL_CERT_FILE at "
        "that product's root certificate, then try again")
