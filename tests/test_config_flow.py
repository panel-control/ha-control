import ipaddress
from urllib.parse import urlparse

from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.setup import async_setup_component

from custom_components.panel_control.core import passphrase
from custom_components.panel_control.const import DOMAIN

from fake_device import DEV, FakeDevice


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    pass


async def _start(hass):
    r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] == FlowResultType.FORM and r["step_id"] == "user" and r["data_schema"] is None
    return r


async def _create(hass):
    r = await _start(hass)
    return await hass.config_entries.flow.async_configure(r["flow_id"], {})


async def test_creates_unbound_entry(hass):
    r = await _create(hass)
    assert r["type"] == FlowResultType.CREATE_ENTRY and r["title"] == "Panel Control"
    d = r["data"]
    assert set(d) == {"passphrase"} and r["result"].unique_id is None
    words = d["passphrase"].split("-")
    assert len(words) == 4 and all(w in passphrase._WORDS for w in words)


async def test_second_entry_allowed(hass):
    await _create(hass)
    assert (await _create(hass))["type"] == FlowResultType.CREATE_ENTRY
    assert len(hass.config_entries.async_entries(DOMAIN)) == 2


async def test_pairing_info_shown(hass):
    hass.config.internal_url = "http://192.168.1.5:8123"
    r = await _start(hass)
    ph = r["description_placeholders"]
    assert ph["base"] == "http://192.168.1.5:8123" and "path" not in ph
    assert len(ph["passphrase"].split("-")) == 4 and ph["url_note"] == ""
    # the entry only exists after the form is submitted
    assert not hass.config_entries.async_entries(DOMAIN)
    done = await hass.config_entries.flow.async_configure(r["flow_id"], {})
    assert done["data"]["passphrase"] == ph["passphrase"]


async def test_pairing_url_host_is_ip_when_no_internal_url(hass):
    hass.config.internal_url = None
    r = await _start(hass)
    ph = r["description_placeholders"]
    ipaddress.ip_address(urlparse(ph["base"]).hostname)
    assert ph["url_note"] == ""


async def test_pairing_hostname_kept_with_note(hass):
    hass.config.internal_url = "http://homeassistant.local:8123"
    ph = (await _start(hass))["description_placeholders"]
    assert ph["base"] == "http://homeassistant.local:8123"
    assert ".local" in ph["url_note"] and "IP" in ph["url_note"]


async def _regenerate(hass, entry):
    r = await hass.config_entries.options.async_init(entry.entry_id)
    assert r["type"] == FlowResultType.FORM and r["step_id"] == "init"
    r = await hass.config_entries.options.async_configure(r["flow_id"], {})
    assert r["step_id"] == "done"
    new = r["description_placeholders"]["passphrase"]
    r = await hass.config_entries.options.async_configure(r["flow_id"], {})
    assert r["type"] == FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    return new


async def test_options_flow_regenerates_passphrase(hass):
    entry = (await _create(hass))["result"]
    old = entry.data["passphrase"]
    new = await _regenerate(hass, entry)
    assert new != old and entry.data["passphrase"] == new


async def test_regeneration_unbinds(hass, hass_client_no_auth):
    entry = (await _create(hass))["result"]
    client = await hass_client_no_auth()
    old = entry.data["passphrase"]
    assert (await FakeDevice(client, old).hello())[0] == 200
    assert entry.data["device_id"] == DEV and entry.unique_id == DEV
    new = await _regenerate(hass, entry)
    assert "device_id" not in entry.data and entry.unique_id is None
    other = "11111111-2222-4333-8444-555555555555"
    assert (await FakeDevice(client, new, other).hello())[0] == 200
    assert entry.data["device_id"] == other


async def test_old_passphrase_401_new_works(hass, hass_client_no_auth):
    entry = (await _create(hass))["result"]
    old = entry.data["passphrase"]
    client = await hass_client_no_auth()
    assert (await FakeDevice(client, old).hello())[0] == 200
    new = await _regenerate(hass, entry)
    assert (await FakeDevice(client, old).hello())[0] == 401
    assert (await FakeDevice(client, new).hello())[0] == 200


@pytest.mark.parametrize("result", [None, "127.0.0.1", "::1", RuntimeError("boom")])
async def test_pairing_without_usable_ip_shows_placeholder(hass, result):
    hass.config.internal_url = None
    kw = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
    with patch("custom_components.panel_control.config_flow.async_get_source_ip", **kw):
        r = await _start(hass)
    ph = r["description_placeholders"]
    assert r["step_id"] == "user" and "<HA-IP>" in ph["base"] and "LAN IP" in ph["url_note"]


async def test_migrate_v1_to_unbound_v2(hass, hass_client_no_auth):
    old = "kitchen_kindle"
    entry = MockConfigEntry(domain=DOMAIN, version=1, unique_id=old, title="Kitchen Kindle",
                            data={"device_id": old, "passphrase": "maple-orbit-tiger-quilt", "name": "Kitchen Kindle"})
    entry.add_to_hass(hass)
    dev = dr.async_get(hass).async_get_or_create(config_entry_id=entry.entry_id, identifiers={(DOMAIN, old)},
                                                 name="Kindle")
    reg = er.async_get(hass)
    ent = reg.async_get_or_create("sensor", DOMAIN, f"{old}_battery_level", config_entry=entry,
                                  device_id=dev.id)
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    assert entry.version == 2 and entry.data == {"passphrase": "maple-orbit-tiger-quilt"}
    assert entry.unique_id is None
    assert reg.async_get(ent.entity_id).unique_id == f"{entry.entry_id}_battery_level"
    assert dr.async_get(hass).async_get_device_by_identifier((DOMAIN, entry.entry_id), entry.entry_id).id == dev.id
    client = await hass_client_no_auth()
    assert (await FakeDevice(client, "maple-orbit-tiger-quilt").hello())[0] == 200  # rebinds, same token
    assert entry.data["device_id"] == DEV
