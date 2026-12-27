"""Container liveness check: ``GET /livez`` on loopback. With operator TLS configured the certificate IS verified: the trust anchor is the
mounted server certificate itself and the expected name is the compose service name (``scripts/make_operator_tls.sh``)."""
from __future__ import annotations

import http.client
import os
import socket
import ssl
import sys
from typing import Mapping


def main(environ: Mapping[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    port = int(env.get("ANZMA_RUNTIME_PORT", "18113"))
    cert = env.get("ANZMA_OPERATOR_TLS_CERT_FILE", "")
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        if cert:
            context = ssl.create_default_context(cafile=cert)
            context.verify_flags |= ssl.VERIFY_X509_PARTIAL_CHAIN      # the anchor is the leaf certificate, not its CA
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            raw = socket.create_connection(("127.0.0.1", port), timeout=3)
            connection.sock = context.wrap_socket(raw, server_hostname=env.get("ANZMA_RUNTIME_TLS_SERVER_NAME", "connector-runtime"))
        connection.request("GET", "/livez")
        return 0 if connection.getresponse().status == 200 else 1
    except (OSError, ValueError, http.client.HTTPException):            # ssl.SSLError is an OSError
        return 1
    finally:
        connection.close()


if __name__ == "__main__":
    sys.exit(main())
