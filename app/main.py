from app.boxes.config.api import load_process_dotenv

load_process_dotenv()   # .env first (it cannot set ANZMA_AUTH_DISABLED); the modules imported below read the environment

from app.boxes.config.api import load_settings  # noqa: E402
from app.shell.app import create_app, create_asgi_app  # noqa: E402
from app.shell.container import build_container  # noqa: E402

# Wiring only (docs/BLACK_BOX_ARCHITECTURE.md section 5). `asgi_app` is what uvicorn serves.
container = build_container(load_settings())
api = create_app(container)
asgi_app = create_asgi_app(api)
