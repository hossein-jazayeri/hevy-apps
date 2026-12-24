"""Entry point: serve the app on localhost only (it has no login of its own)."""

import os
from pathlib import Path

import uvicorn
from dotenv import load_dotenv

from hevy_substitutes.auth import OAuth, TokenStore
from hevy_substitutes.web import create_app

TOKEN_FILE = Path(__file__).resolve().parents[2] / "data" / "tokens.json"


def main() -> None:
    load_dotenv()
    client_id = os.environ.get("EXERCISE_SUBSTITUTION_CLIENT_ID")
    client_secret = os.environ.get("EXERCISE_SUBSTITUTION_CLIENT_SECRET")
    if not client_id or not client_secret:
        raise SystemExit(
            "EXERCISE_SUBSTITUTION_CLIENT_ID and EXERCISE_SUBSTITUTION_CLIENT_SECRET"
            " must be set (put them in .env)"
        )
    app = create_app(OAuth(client_id, client_secret, TokenStore(TOKEN_FILE)))
    # No access log: the sign-in callback carries its code in the URL.
    uvicorn.run(app, host="127.0.0.1", port=8000, access_log=False)


if __name__ == "__main__":
    main()
