"""TLS context that trusts what the operating system trusts.

Some Python builds ship without the macOS keychain roots (or a corporate root
certificate the Mac trusts), so government sites fail with
CERTIFICATE_VERIFY_FAILED while curl and the browser work. We add the
system's roots to Python's default store. Verification is never disabled.
"""

from __future__ import annotations

import functools
import os
import ssl
import subprocess
import sys
import tempfile


@functools.lru_cache(maxsize=1)
def context() -> ssl.SSLContext:
    ctx = ssl.create_default_context()
    try:
        import certifi  # type: ignore
        ctx.load_verify_locations(certifi.where())
    except Exception:
        pass
    if sys.platform == "darwin":
        try:
            pem = subprocess.run(
                ["security", "find-certificate", "-a", "-p",
                 "/System/Library/Keychains/SystemRootCertificates.keychain",
                 "/Library/Keychains/System.keychain"],
                capture_output=True, text=True, timeout=20).stdout
            if "BEGIN CERTIFICATE" in pem:
                with tempfile.NamedTemporaryFile("w", suffix=".pem", delete=False) as f:
                    f.write(pem)
                ctx.load_verify_locations(f.name)
                os.unlink(f.name)
        except Exception:
            pass
    return ctx
