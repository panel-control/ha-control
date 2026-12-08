"""Contract HTTP views: a thin aiohttp adapter over the vendored core. HA auth is bypassed on purpose:
the core checks the bearer passphrase. All protocol logic lives in core/."""
from __future__ import annotations

from aiohttp import web
from homeassistant.components.http import HomeAssistantView

from .const import DOMAIN
from .core import Request, dumps


class _View(HomeAssistantView):
    requires_auth = False
    endpoint = ""

    async def _serve(self, request: web.Request, method: str) -> web.Response:
        body = None
        if method == "POST":
            try:
                body = await request.json()
            except Exception:  # noqa: BLE001 - any parse failure is invalid_payload
                pass
        # request.remote is the socket peer; behind a proxy HA's forwarded-header middleware decides it
        status, out = await request.app["hass"].data[DOMAIN]["server"].handle(Request(
            method, self.endpoint, request.remote or "", request.headers, request.query, body))
        return web.Response(text=dumps(out), content_type="application/json", status=status)

    async def get(self, request):
        return await self._serve(request, "GET")

    async def post(self, request):
        return await self._serve(request, "POST")


def _view(endpoint: str) -> type[_View]:
    return type(f"{endpoint.title()}View", (_View,), {
        "endpoint": endpoint, "url": f"/api/panel_control/{endpoint}", "name": f"api:panel_control:{endpoint}"})


VIEWS = [_view(e) for e in ("hello", "state", "commands", "config")]
