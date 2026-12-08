"""Contract HTTP views. HA auth is bypassed on purpose: the bearer passphrase is checked instead.

Check order: lockout (by socket peer, never X-Forwarded-For), token, X-Panel-Device, binding,
then hello_required / unsupported_contract, then body validation.
"""
from __future__ import annotations

import json
import logging
import math
import re

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.helpers.dispatcher import async_dispatcher_send

from . import passphrase as pp
from .const import DOMAIN, hello_signal
from .enablement import compute_enabled
from .runtime import CATALOG

_LOGGER = logging.getLogger(__name__)

MAX_WAIT_S = 55
MAX_STR = 200
HEARTBEAT_S = 60
POLL_WAIT_S = 25
_DEVICE_REQ = ("name", "manufacturer", "model", "sw_version")
_DEVICE_OPT = ("hw_version", "mac", "serial_number")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def signal(entry_id: str) -> str:
    return f"{DOMAIN}_state_{entry_id}"


def _dump(body, status=200) -> web.Response:
    return web.Response(text=json.dumps(body, separators=(",", ":")),
                        content_type="application/json", status=status)


def _err(status: int, code: str, detail: str | None = None) -> web.Response:
    body = {"error": code}
    if detail:
        body["detail"] = detail
    return _dump(body, status)


MAX_TIME = 4102444800  # year 2100


def _num(v) -> bool:
    if isinstance(v, bool):
        return False
    if isinstance(v, int):
        try:
            float(v)  # must be float-convertible: later HA/entity code calls float()
        except OverflowError:
            return False
        return True
    return isinstance(v, float) and math.isfinite(v)


def _keys_ok(d, required, optional=()) -> bool:
    return isinstance(d, dict) and set(required) <= set(d) <= set(required) | set(optional)


def _validate_hello(b) -> str | None:
    if not _keys_ok(b, ("contract", "agent_version", "device", "capabilities")):
        return "bad hello shape"
    if not isinstance(b["agent_version"], str) or len(b["agent_version"]) > MAX_STR:
        return "agent_version"
    d = b["device"]
    if not _keys_ok(d, _DEVICE_REQ, _DEVICE_OPT) or not all(isinstance(v, str) and len(v) <= MAX_STR for v in d.values()):
        return "bad device"
    caps = b["capabilities"]
    if not isinstance(caps, list):
        return "capabilities"
    seen = set()
    for c in caps:
        if not _keys_ok(c, ("id",), ("min", "max")):
            return "bad capability"
        if not isinstance(c["id"], str) or c["id"] not in CATALOG or c["id"] in seen:
            return "unknown or duplicate capability"
        seen.add(c["id"])
        if not all(_num(c[k]) for k in ("min", "max") if k in c):
            return "bad min/max"
        if "min" in c and "max" in c and c["min"] > c["max"]:
            return "min greater than max"
    return None


def _validate_state(b) -> str | None:
    if not _keys_ok(b, ("time", "values", "acks")):
        return "bad state shape"
    if isinstance(b["time"], bool) or not isinstance(b["time"], int) or not 0 <= b["time"] <= MAX_TIME:
        return "time"
    if not isinstance(b["values"], dict):
        return "values"
    for k, v in b["values"].items():
        if k not in CATALOG:
            return f"unknown capability {k}"
        if v is not None and not isinstance(v, (bool, str)) and not _num(v):
            return f"bad value for {k}"
    if not isinstance(b["acks"], list):
        return "acks"
    for a in b["acks"]:
        if not _keys_ok(a, ("id", "ok"), ("error",)) or not isinstance(a["id"], str) \
                or not isinstance(a["ok"], bool) or not isinstance(a.get("error", ""), str):
            return "bad ack"
    return None


class _Base(HomeAssistantView):
    requires_auth = False

    def _auth(self, request: web.Request):
        """Return (entry_id, runtime) or an error response; binds an unbound entry to X-Panel-Device.

        The lockout key is request.remote (the socket peer), never X-Forwarded-For; behind a
        reverse proxy HA's own forwarded-header middleware decides what request.remote is.
        """
        hass = request.app["hass"]
        data = hass.data.get(DOMAIN, {})
        lockout, ip = data.get("lockout"), request.remote
        if lockout and lockout.is_locked(ip):
            _LOGGER.debug("Request from %s rejected: locked out", ip)
            return _err(429, "locked_out")
        h = request.headers.get("Authorization", "")
        scheme, _, token = h.partition(" ")
        found = next(((eid, rt) for eid, (rt, stored) in data.get("entries", {}).items()
                      if scheme.lower() == "bearer" and token.strip() and pp.matches(stored, token)), None)
        if found is None:
            lockout.record_failure(ip)
            _LOGGER.warning("Unauthorized request from %s: token matches no entry", ip)
            if lockout.is_locked(ip):
                _LOGGER.warning("Too many failed auth attempts from %s: locked out", ip)
            return _err(401, "unauthorized")
        lockout.record_success(ip)
        eid, rt = found
        device_id = request.headers.get("X-Panel-Device", "")
        if not _UUID.fullmatch(device_id):
            _LOGGER.warning("Bad X-Panel-Device header from %s", ip)
            return _err(400, "bad_device_id")
        entries = hass.config_entries
        entry = entries.async_get_entry(eid)
        bound = entry.data.get("device_id")
        if bound is None:
            if any(e.data.get("device_id") == device_id for e in entries.async_entries(DOMAIN)):
                _LOGGER.warning("Entry %s: device %s is already bound to another entry", eid, device_id)
                return _err(409, "device_mismatch")
            entries.async_update_entry(entry, data={**entry.data, "device_id": device_id},
                                       unique_id=device_id)
            _LOGGER.info("Entry %s: bound to device %s", eid, device_id)
        elif bound != device_id:
            _LOGGER.warning("Entry %s: device_mismatch, bound to %s but request has %s", eid, bound, device_id)
            return _err(409, "device_mismatch")
        _LOGGER.debug("Authenticated request: entry %s device %s", eid, device_id)
        rt.touch()
        return eid, rt

    def _gate(self, request):
        """Auth plus the hello_required check for state/commands/config."""
        a = self._auth(request)
        if isinstance(a, web.Response):
            return a
        if a[1].needs_hello:
            _LOGGER.debug("hello_required for entry %s", a[0])
            return _err(409, "hello_required")
        return a

    @staticmethod
    async def _json(request):
        try:
            return await request.json()
        except Exception:  # noqa: BLE001 - any parse failure is invalid_payload
            return None


class HelloView(_Base):
    url = "/api/panel_control/hello"
    name = "api:panel_control:hello"

    async def post(self, request):
        a = self._auth(request)
        if isinstance(a, web.Response):
            return a
        eid, rt = a
        body = await self._json(request)
        if isinstance(body, dict) and "contract" in body and not (
                type(body["contract"]) is int and body["contract"] == 2):
            _LOGGER.warning("Entry %s: unsupported contract %r", eid, str(body["contract"])[:20])
            return _err(400, "unsupported_contract")
        if (bad := _validate_hello(body)) is not None:
            _LOGGER.warning("Entry %s: invalid hello payload: %s", eid, bad)
            return _err(400, "invalid_payload", bad)
        old = set(rt.declared)
        rt.apply_hello(body)
        if set(rt.declared) != old:
            _LOGGER.info("Entry %s: hello from %s, agent %s, contract 2, capabilities %s", eid,
                         rt.device.get("model"), body["agent_version"], sorted(rt.declared))
        else:
            _LOGGER.debug("Entry %s: hello, capabilities unchanged", eid)
        rt.set_enabled(compute_enabled(request.app["hass"], eid, rt))
        async_dispatcher_send(request.app["hass"], hello_signal(eid))
        return _dump({"contract": 2, "heartbeat_s": HEARTBEAT_S, "poll_wait_s": POLL_WAIT_S,
                      "config": rt.config(rt.enabled)})


class StateView(_Base):
    url = "/api/panel_control/state"
    name = "api:panel_control:state"

    async def post(self, request):
        a = self._gate(request)
        if isinstance(a, web.Response):
            return a
        eid, rt = a
        body = await self._json(request)
        if (bad := _validate_state(body)) is not None:
            _LOGGER.warning("Entry %s: invalid state payload: %s", eid, bad)
            return _err(400, "invalid_payload", bad)
        _LOGGER.debug("Entry %s: state with %d values, %d acks", eid, len(body["values"]), len(body["acks"]))
        values = rt.apply_state(body, rt.enabled)
        async_dispatcher_send(request.app["hass"], signal(eid), values)
        return _dump({"config_rev": rt.config(rt.enabled)["config_rev"]})


class CommandsView(_Base):
    url = "/api/panel_control/commands"
    name = "api:panel_control:commands"

    async def get(self, request):
        a = self._gate(request)
        if isinstance(a, web.Response):
            return a
        eid, rt = a
        try:
            wait = float(request.query.get("wait", 0))
        except ValueError:
            wait = 0
        wait = min(wait, MAX_WAIT_S) if wait > 0 else 0  # inf clamps, nan/negative are 0
        cmds = await rt.wait_commands(wait)
        rt.touch()
        _LOGGER.debug("Entry %s: long-poll (wait %.0fs) returned %d commands", eid, wait, len(cmds))
        return _dump({"config_rev": rt.config(rt.enabled)["config_rev"], "commands": [
            {"id": c["id"], "capability": c["capability"], "value": c["value"],
             "issued_at": c["issued_at"]} for c in cmds]})


class ConfigView(_Base):
    url = "/api/panel_control/config"
    name = "api:panel_control:config"

    async def get(self, request):
        a = self._gate(request)
        if isinstance(a, web.Response):
            return a
        c = a[1].config(a[1].enabled)
        _LOGGER.debug("Entry %s: config served, rev %s", a[0], c["config_rev"])
        return _dump({"config_rev": c["config_rev"], "enabled": c["enabled"],
                      "interval_s": c["interval_s"]})
