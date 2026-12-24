"""Entry point. Run one process only: the refresh locks are held in memory."""

import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from apps import registry
from hevy_core.auth import OAuth
from hevy_core.config import ConfigError, load_config
from hevy_core.store import Store, local_key
from hevy_core.web import create_app


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # The HTTP client logs full request URLs at INFO.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        config = load_config(os.environ, Path(__file__).resolve().parents[2] / "data")
        key = config.encryption_key or local_key(config.data_dir / "token.key")
        store = Store(config.data_dir / "sessions.sqlite3", key)
        app = create_app(config, OAuth(config, store), registry.ALL)
    except (ConfigError, ValueError) as error:
        raise SystemExit(f"Configuration error: {error}") from None
    # No access log: the sign-in callback carries its code in the URL.
    uvicorn.run(app, host=config.bind_host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
