"""Panel Control integration.

Persistence: one Store per entry (`panel_control.<entry_id>`) holds the declared
capabilities and the hello device block (without serial_number), so entities exist
(unavailable) after a restart until the device sends hello again.
"""
import logging
from datetime import timedelta

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.helpers.storage import Store

from .const import DOMAIN, hello_signal
from .enablement import compute_enabled, default_enabled
from .entity import device_kwargs
from .lockout import Lockout
from .runtime import CATALOG, DeviceRuntime
from .views import _num, CommandsView, ConfigView, HEARTBEAT_S, HelloView, StateView
from .views import signal as state_signal

_LOGGER = logging.getLogger(__name__)
PLATFORMS = ["number", "light", "switch", "button", "sensor", "binary_sensor"]
_SAFE_DEVICE = ("name", "manufacturer", "model", "sw_version", "hw_version", "mac")


def _clean_caps(items: list) -> list[dict]:
    """Keep known, unique ids; keep min/max only if both are finite numbers (or absent) and ordered."""
    out: dict[str, dict] = {}
    for c in items:
        if not isinstance(c, dict) or not isinstance(c.get("id"), str) or c["id"] not in CATALOG \
                or c["id"] in out:
            continue
        b = {k: c[k] for k in ("min", "max") if k in c}
        if not all(_num(v) for v in b.values()) or (len(b) == 2 and b["min"] > b["max"]):
            b = {}
        out[c["id"]] = {"id": c["id"], **b}
    return list(out.values())


def _store(hass: HomeAssistant, key: str) -> Store:
    return Store(hass, 1, f"{DOMAIN}.{key}")


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    hass.data.setdefault(DOMAIN, {"lockout": Lockout(), "entries": {}})
    for view in (HelloView, StateView, CommandsView, ConfigView):
        hass.http.register_view(view())
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    try:
        return await _setup(hass, entry)
    except BaseException:
        # a failed setup must not leave a live runtime that still authenticates devices
        rt = hass.data[DOMAIN]["entries"].pop(entry.entry_id, (None,))[0]
        if rt:
            rt.close()
        raise


async def _setup(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    key = entry.entry_id  # the device id is only known after binding
    store = _store(hass, key)
    try:
        saved = await store.async_load()
    except Exception:  # noqa: BLE001 - e.g. unknown stored version: start empty, hello refills it
        _LOGGER.warning("Entry %s: stored data unreadable, starting empty", key)
        saved = None
    if not isinstance(saved, dict):
        saved = {}
    caps = saved.get("declared")
    caps = _clean_caps(caps) if isinstance(caps, list) else []
    dev = saved.get("device")
    dev = {k: v for k, v in dev.items() if k in _SAFE_DEVICE and isinstance(v, str)} \
        if isinstance(dev, dict) else {}
    rt = DeviceRuntime(key, default_enabled)
    # no hello yet: state/commands/config answer 409 until one arrives
    rt.restore(caps, dev)
    hass.data[DOMAIN]["entries"][entry.entry_id] = (rt, entry.data["passphrase"])
    entry.async_on_unload(entry.add_update_listener(_reload))  # new passphrase takes effect at once

    def sync_device() -> None:
        dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id,
                                               **device_kwargs(entry, rt))

    async def on_hello() -> None:
        sync_device()
        await store.async_save({"declared": list(rt.declared.values()), "device": rt.device})

    @callback
    def tick(_now) -> None:
        async_dispatcher_send(hass, state_signal(key), {})

    sync_device()
    entry.async_on_unload(async_dispatcher_connect(hass, hello_signal(key), on_hello))
    # brightness used to be a number entity: drop the orphan before platforms are set up
    reg = er.async_get(hass)
    for e in er.async_entries_for_config_entry(reg, entry.entry_id):
        if e.domain == "number" and e.unique_id == f"{key}_brightness":
            reg.async_remove(e.entity_id)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    @callback
    def sync_enabled() -> None:
        rt.set_enabled(compute_enabled(hass, entry.entry_id, rt))

    @callback
    def on_registry(event: Event) -> None:
        if event.data["action"] == "remove":  # entry already gone, cannot tell whose it was
            return sync_enabled()
        e = er.async_get(hass).async_get(event.data["entity_id"])
        if e and e.platform == DOMAIN and e.unique_id.startswith(f"{key}_"):
            sync_enabled()

    sync_enabled()
    entry.async_on_unload(hass.bus.async_listen(er.EVENT_ENTITY_REGISTRY_UPDATED, on_registry))
    # entities re-check availability, so they go unavailable after 3 missed heartbeats
    entry.async_on_unload(async_track_time_interval(
        hass, tick, timedelta(seconds=HEARTBEAT_S)))
    _LOGGER.info("Set up entry %s (device %s)", entry.entry_id, entry.data.get("device_id", "not bound yet"))
    return True


async def _reload(hass: HomeAssistant, entry: ConfigEntry) -> None:
    if hass.data[DOMAIN]["entries"].get(entry.entry_id, (None, None))[1] == entry.data["passphrase"]:
        return  # binding only changes device_id: nothing to reload
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if ok:
        found = hass.data[DOMAIN]["entries"].pop(entry.entry_id, None)
        if found:
            found[0].close()
        _LOGGER.info("Unloaded entry %s", entry.entry_id)
    return ok


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    await _store(hass, entry.entry_id).async_remove()


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """v1 (named device_id, name) to v2 (unbound: the device binds itself, same passphrase)."""
    if entry.version == 1:
        old = entry.data["device_id"]
        await er.async_migrate_entries(hass, entry.entry_id, lambda e: {
            "new_unique_id": f"{entry.entry_id}_{e.unique_id[len(old) + 1:]}"}
            if e.unique_id.startswith(f"{old}_") else None)
        reg = dr.async_get(hass)
        for dev in dr.async_entries_for_config_entry(reg, entry.entry_id):
            if (DOMAIN, old) in dev.identifiers:
                reg.async_update_device(dev.id, new_identifiers={(DOMAIN, entry.entry_id)})
        saved = await _store(hass, old).async_load()
        if saved:
            await _store(hass, entry.entry_id).async_save(saved)
        await _store(hass, old).async_remove()
        hass.config_entries.async_update_entry(
            entry, data={"passphrase": entry.data["passphrase"]}, unique_id=None, version=2)
        _LOGGER.info("Migrated entry %s from version 1 to 2", entry.entry_id)
    return True
