"""One TLS context for every HTTPS request.

Some Windows setups lack intermediate/root certificates that GitHub's CDNs and Amazon S3
use (observed: CERTIFICATE_VERIFY_FAILED for user-attachments on S3, later also for
api.github.com). certifi's current CA bundle is used when it is installed.
"""
from __future__ import annotations

import ssl
from functools import lru_cache


@lru_cache(maxsize=1)
def ssl_context() -> ssl.SSLContext:
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        return ssl.create_default_context()
