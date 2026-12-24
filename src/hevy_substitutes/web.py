"""Sign-in with Hevy, then routines, one routine, and an exercise's Substitutes tab."""

from collections.abc import Callable, Iterator
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated

import httpx2
import jinja2
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi import Path as PathParam
from fastapi.responses import RedirectResponse, Response
from fastapi.templating import Jinja2Templates
from starlette.middleware.trustedhost import TrustedHostMiddleware

from hevy_substitutes.auth import SCOPES, AuthError, NotConnected, OAuth
from hevy_substitutes.hevy import Hevy, HevyError
from hevy_substitutes.substitutes import suggest

LOCAL_ORIGINS = frozenset({"http://127.0.0.1:8000", "http://localhost:8000"})
_HINTS = {
    401: " Connect again at /connect.",
    403: " Check that your Hevy OAuth app has the scopes " + ", ".join(SCOPES) + ".",
    429: " Hevy's rate limit was reached; wait a few minutes.",
}

RoutineId = Annotated[str, PathParam(pattern=r"^[A-Za-z0-9-]{1,64}$")]


def create_app(
    oauth: OAuth,
    *,
    transport: httpx2.BaseTransport | None = None,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> FastAPI:
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    # A foreign host name pointed at 127.0.0.1 must not be able to read these pages.
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])
    environment = jinja2.Environment(
        loader=jinja2.FileSystemLoader(Path(__file__).parent / "templates"), autoescape=True
    )
    pages = Jinja2Templates(env=environment)

    def client() -> Iterator[Hevy]:
        hevy = Hevy(oauth, transport)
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
    def start() -> Response:
        return RedirectResponse(oauth.authorize_url(), status_code=303)

    @app.get("/oauth/callback")
    def callback(
        request: Request,
        state: str | None = None,
        code: str | None = None,
        error: str | None = None,
    ) -> Response:
        oauth.check_state(state)
        if error or not code:
            return error_page(request, "Hevy did not grant access.", 400)
        oauth.connect(code)
        # Redirect so that the code does not stay in the address bar.
        return RedirectResponse("/", status_code=303)

    @app.post("/disconnect")
    def disconnect(request: Request) -> Response:
        if request.headers.get("origin") not in LOCAL_ORIGINS:
            raise HTTPException(403, "Not sent from this app")
        oauth.disconnect()
        return RedirectResponse("/connect", status_code=303)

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
