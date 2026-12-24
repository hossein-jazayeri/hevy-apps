"""The service every app plugs into: home page, sign-in, privacy notice and error pages."""

import logging
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import httpx2
import jinja2
from fastapi import APIRouter, FastAPI, HTTPException, Request
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from hevy_core.auth import (
    SCOPES,
    SESSION_LIFETIME_S,
    AuthError,
    NotConnected,
    OAuth,
)
from hevy_core.cache import ExpiringCache
from hevy_core.config import Config, ConfigError
from hevy_core.hevy import Hevy, HevyError

log = logging.getLogger(__name__)

_HINTS = {
    401: " Connect again at /connect.",
    403: " Check that your Hevy OAuth app has the scopes " + ", ".join(SCOPES) + ".",
    429: " Hevy's rate limit was reached; wait a few minutes.",
}


@dataclass(frozen=True, slots=True)
class Platform:
    """Everything an app gets from the service."""

    render: Callable[[Request, str, dict], Response]
    # ``hevy(cache)`` is a dependency giving the client of the signed-in user.
    hevy: Callable[[ExpiringCache | None], Callable[[Request], Iterator[Hevy]]]
    # Register what to delete when a user's data must go; the argument is the user id.
    on_forget: Callable[[Callable[[str], None]], None]
    now: Callable[[], datetime]


@dataclass(frozen=True, slots=True)
class HevyApp:
    """One app, served under ``/<slug>``.

    Its templates are named ``<slug>/<file>``, and must include ``privacy.html``: what the app
    reads and keeps, shown in the shared privacy notice.
    """

    slug: str
    name: str
    summary: str
    templates: Path
    routes: Callable[[Platform], APIRouter]
    detail: str = ""  # more about the app, shown on the home page


def _enabled(config: Config, apps: Sequence[HevyApp]) -> tuple[HevyApp, ...]:
    if config.enabled_apps is None:
        return tuple(apps)
    if unknown := config.enabled_apps - {a.slug for a in apps}:
        raise ConfigError(f"ENABLED_APPS names unknown apps: {', '.join(sorted(unknown))}")
    return tuple(a for a in apps if a.slug in config.enabled_apps)


def create_app(
    config: Config,
    oauth: OAuth,
    apps: Sequence[HevyApp],
    *,
    transport: httpx2.BaseTransport | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastAPI:
    apps = _enabled(config, apps)
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # A foreign host name pointed at 127.0.0.1 must not be able to read these pages.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=config.allowed_hosts)
    # Each app's templates sit under its own prefix, so two apps can use the same file names.
    environment = jinja2.Environment(
        loader=jinja2.ChoiceLoader(
            [
                jinja2.FileSystemLoader(Path(__file__).parent / "templates"),
                jinja2.PrefixLoader({a.slug: jinja2.FileSystemLoader(a.templates) for a in apps}),
            ]
        ),
        autoescape=True,
    )
    environment.globals.update(config=config, apps=apps)
    pages = Jinja2Templates(env=environment)
    # "__Host-" makes the browser insist on Secure, Path=/ and no Domain.
    cookie = "__Host-session" if config.hosted else "session"

    def render(request: Request, name: str, context: dict, status: int = 200) -> Response:
        return pages.TemplateResponse(request, name, context, status_code=status)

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

    def hevy(cache: ExpiringCache | None = None) -> Callable[[Request], Iterator[Hevy]]:
        def client(request: Request) -> Iterator[Hevy]:
            session_id = request.cookies.get(cookie)
            api = Hevy(
                partial(oauth.access_token, session_id),
                transport,
                # Per user, because the list includes their custom exercises.
                cache and (lambda load: cache.get(oauth.user_id(session_id), load)),
            )
            try:
                yield api
            finally:
                api.close()

        return client

    def error_page(request: Request, message: str, status: int) -> Response:
        return render(request, "error.html", {"message": message}, status)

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

    @app.get("/")
    def home(request: Request) -> Response:
        return render(request, "home.html", {})

    @app.get("/connect")
    def connect(request: Request) -> Response:
        return render(request, "connect.html", {})

    @app.get("/privacy")
    def privacy(request: Request) -> Response:
        return render(request, "privacy.html", {})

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

    platform = Platform(render=render, hevy=hevy, on_forget=oauth.on_forget, now=now)
    for each in apps:
        app.include_router(each.routes(platform), prefix=f"/{each.slug}")

    return app
