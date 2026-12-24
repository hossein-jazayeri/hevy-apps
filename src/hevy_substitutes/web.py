"""Sign-in with Hevy, then routines, one routine, and an exercise's Substitutes tab."""

import logging
from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from functools import partial
from pathlib import Path
from typing import Annotated

import httpx2
import jinja2
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from hevy_substitutes.auth import (
    SCOPES,
    SESSION_LIFETIME_S,
    AuthError,
    NotConnected,
    OAuth,
)
from hevy_substitutes.cache import TEMPLATE_LIFETIME_S, ExpiringCache
from hevy_substitutes.config import Config
from hevy_substitutes.hevy import Hevy, HevyError
from hevy_substitutes.substitutes import suggest

log = logging.getLogger(__name__)

_HINTS = {
    401: " Connect again at /connect.",
    403: " Check that your Hevy OAuth app has the scopes " + ", ".join(SCOPES) + ".",
    429: " Hevy's rate limit was reached; wait a few minutes.",
}

RoutineId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9-]{1,64}$")]


def create_app(
    config: Config,
    oauth: OAuth,
    *,
    transport: httpx2.BaseTransport | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # A foreign host name pointed at 127.0.0.1 must not be able to read these pages.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.allowed_hosts)
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(Path(__file__).parent / "templates"), autoescape=True
    )
    environment.globals.update(config=config)
    pages = Jinja2Templates(env=environment)
    # "__Host-" makes the browser insist on Secure, Path=/ and no Domain.
    cookie = "__Host-session" if config.hosted else "session"

    def set_session(response: Response, session_id: str) -> None:
        response.set_cookie(
            cookie,
            session_id,
            max_age=SESSION_LIFETIME_S,
            httponly=True,
            samesite="lax",
            secure=config.base_url.startswith("https"),
        )

    @app.middleware("http")
    async def security_headers(request: Request, call_next: Callable) -> Response:
        response = await call_next(request)
        response.headers["Cache-Control"] = "no-store"
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["X-Content-Type-Options"] = "nosniff"
        if config.hosted:
            response.headers["Strict-Transport-Security"] = "max-age=31536000"
        return response

    # Per user, because the list includes their custom exercises.
    templates = ExpiringCache(TEMPLATE_LIFETIME_S)
    oauth.on_forget = templates.drop

    def client(request: Request) -> Iterator[Hevy]:
        session_id = request.cookies.get(cookie)
        hevy = Hevy(
            partial(oauth.access_token, session_id),
            transport,
            lambda load: templates.get(oauth.user_id(session_id), load),
        )
        try:
            yield hevy
        finally:
            hevy.close()

    Client = Annotated[Hevy, Depends(client)]

    def error_page(request: Request, message: str, status: int) -> Response:
        return pages.TemplateResponse(
            request, "error.html", {"message": message}, status_code=status
        )

    @app.exception_handler(HevyError)
    def hevy_failed(request: Request, error: HevyError) -> Response:
        log.warning("%s", error)  # the status and API path only
        message = f"{error}.{_HINTS.get(error.status, '')}"
        return error_page(request, message, 404 if error.status == 404 else 502)

    @app.exception_handler(AuthError)
    def auth_failed(request: Request, error: AuthError) -> Response:
        return error_page(request, str(error), 502)

    @app.exception_handler(NotConnected)
    def not_connected(request: Request, error: NotConnected) -> Response:
        return RedirectResponse("/connect", status_code=303)

    @app.get("/connect")
    def connect(request: Request) -> Response:
        return pages.TemplateResponse(request, "connect.html", {})

    @app.get("/privacy")
    def privacy(request: Request) -> Response:
        return pages.TemplateResponse(request, "privacy.html", {})

    @app.get("/oauth/start")
    def start(request: Request) -> Response:
        # The cookie must be set on the host Hevy sends the browser back to.
        base = httpx2.URL(config.base_url)
        if request.url.hostname != base.host:
            return RedirectResponse(f"{config.base_url}/oauth/start", status_code=303)
        session_id, url = oauth.start(request.cookies.get(cookie))
        response = RedirectResponse(url, status_code=303)
        set_session(response, session_id)
        return response

    @app.get("/oauth/callback")
    def callback(
        request: Request,
        state: str | None = None,
        code: str | None = None,
        error: str | None = None,
    ) -> Response:
        oauth.check_state(request.cookies.get(cookie), state)
        if error or not code:
            return error_page(request, "Hevy did not grant access.", 400)
        # Redirect so that the code does not stay in the address bar.
        response = RedirectResponse("/", status_code=303)
        set_session(response, oauth.connect(code))
        return response

    @app.post("/disconnect")
    def disconnect(request: Request) -> Response:
        if request.headers.get("origin") not in config.allowed_origins:
            raise HTTPException(403, "Not sent from this app")
        oauth.disconnect(request.cookies.get(cookie))
        response = RedirectResponse("/connect", status_code=303)
        response.delete_cookie(cookie, secure=config.base_url.startswith("https"))
        return response

    @app.get("/")
    def routines(request: Request, hevy: Client) -> Response:
        return pages.TemplateResponse(request, "routines.html", {"routines": hevy.routines()})

    @app.get("/routines/{routine_id}")
    def routine(request: Request, routine_id: RoutineId, hevy: Client) -> Response:
        return pages.TemplateResponse(
            request, "routine.html", {"routine": hevy.routine(routine_id)}
        )

    @app.get("/routines/{routine_id}/exercises/{index}/substitutes")
    def substitutes(request: Request, routine_id: RoutineId, index: int, hevy: Client) -> Response:
        found = hevy.routine(routine_id)
        exercise = next((e for e in found.exercises if e.index == index), None)
        if exercise is None:
            raise HTTPException(404, "No such exercise in this routine")
        items = suggest(hevy, found, exercise, now())
        context = {
            "routine": found,
            "exercise": exercise,
            "substitutes": items,
        }
        return pages.TemplateResponse(request, "substitutes.html", context)

    return app
