import json
import tempfile
from pathlib import Path

import jsonschema
import pytest
from panel_control_client import SimClient

DEV = "0b9d7f2e-4c1a-4e5b-9a3d-6f1e2c3b4a5d"
CONTRACT = Path(__file__).resolve().parents[1] / "contract"
SCHEMA = {"hello": "hello-response", "state": "state-response", "commands": "commands-response", "config": "config"}
_open: list = []
_state = tempfile.TemporaryDirectory()




class HADevice(SimClient):
    """SimClient that also validates every response body against the contract schemas."""

    async def call(self, method, endpoint, body=None, query=None, timeout=10):
        r = await super().call(method, endpoint, body, query, timeout)
        name = SCHEMA[endpoint] if r.status == 200 else "error"
        jsonschema.validate(r.data, json.loads((CONTRACT / "schema" / f"{name}.schema.json").read_text()))
        return r


def fixture(name):
    return json.loads((CONTRACT / "fixtures" / "valid" / f"{name}.json").read_text())


def device(client, token, device_id=DEV):
    """A SimClient (ey21 fixture identity/capabilities) talking to the aiohttp test server; device_id=None omits the header."""
    h = fixture("hello-ey21")
    c = HADevice(str(client.make_url("/")), token, tempfile.mkdtemp(dir=_state.name),
                 capabilities=h["capabilities"], device=h["device"])
    c.device_id = device_id
    _open.append(c)
    return c


@pytest.fixture(autouse=True)
async def _close_devices():
    yield
    while _open:
        await _open.pop().stop()
