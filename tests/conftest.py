"""No test may reach the real Hevy API."""

import httpx2
import pytest


@pytest.fixture(autouse=True)
def _block_live_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def blocked(self: httpx2.HTTPTransport, request: httpx2.Request) -> httpx2.Response:
        raise RuntimeError(f"live HTTP blocked in tests: {request.method} {request.url}")

    monkeypatch.setattr(httpx2.HTTPTransport, "handle_request", blocked)
