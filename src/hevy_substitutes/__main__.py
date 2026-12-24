"""Entry point. Run one process only: the refresh locks are held in memory."""

import logging
import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from hevy_substitutes.auth import OAuth
from hevy_substitutes.config import ConfigError, load_config
from hevy_substitutes.store import Store, local_key
from hevy_substitutes.web import create_app


def main() -> None:
    load_dotenv()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    # The HTTP client logs full request URLs at INFO.
    logging.getLogger("httpx2").setLevel(logging.WARNING)
    try:
        config = load_config(os.environ, Path(__file__).resolve().parents[2] / "data")
        key = config.encryption_key or local_key(config.data_dir / "token.key")
        store = Store(config.data_dir / "sessions.sqlite3", key)
    except (ConfigError, ValueError) as error:
        raise SystemExit(f"Configuration error: {error}") from None
    app = create_app(config, OAuth(config, store))
    # No access log: the sign-in callback carries its code in the URL.
    uvicorn.run(app, host=config.bind_host, port=config.port, access_log=False)


if __name__ == "__main__":
    main()
