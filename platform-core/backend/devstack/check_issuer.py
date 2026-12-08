"""Run inside the API container by ``scripts/dev.sh``: the configured OIDC issuer answers its discovery
document from here, and the document names exactly that issuer (OIDC Discovery §4.3). TLS is verified
against PLATFORM_OIDC_CA_FILE (the dev stack's own CA), as the API's OIDC client does."""

from __future__ import annotations

import json
import os
import ssl
import sys
import urllib.request


def main() -> int:
    issuer = os.environ["PLATFORM_OIDC_ISSUER"]
    url = issuer.rstrip("/") + "/.well-known/openid-configuration"
    try:
        tls = ssl.create_default_context(cafile=os.environ.get("PLATFORM_OIDC_CA_FILE") or None)
        with urllib.request.urlopen(url, timeout=5, context=tls) as res:
            doc = json.load(res)
    except OSError as exc:
        print(f"[check_issuer] unreachable from the API container: {url} ({exc.__class__.__name__})")
        return 1
    if doc.get("issuer") != issuer:
        print(f"[check_issuer] issuer mismatch: configured {issuer!r}, discovery says {doc.get('issuer')!r}")
        return 1
    print(f"[check_issuer] ok from the API container: {issuer}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
