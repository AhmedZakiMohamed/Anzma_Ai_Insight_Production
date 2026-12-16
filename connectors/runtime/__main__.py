"""``python -m connectors.runtime``: run the connector runtime as a service (configuration comes from ANZMA_* environment variables)."""
import logging
import os

from .service import main

code = main()
if code == 1:    # a run is still in flight and cannot be cancelled: leave now rather than wait for it at interpreter exit
    logging.shutdown()
    os._exit(1)
raise SystemExit(code)
