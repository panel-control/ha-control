import asyncio
import json
from unittest.mock import patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from homeassistant.helpers import device_registry as dr
from homeassistant.setup import async_setup_component

from custom_components.panel_control.core import Request, handlers
from custom_components.panel_control.core.lockout import Lockout
from custom_components.panel_control.const import DOMAIN

from conftest import CONTRACT, DEV, device

OTHER = "11111111-2222-4333-8444-555555555555"

PASS = "maple-orbit-tiger-quilt-ember"
BASE = "/api/panel_control"


@pytest.fixture(autouse=True)
def _enable(enable_custom_integrations):
    pass


@pytest.fixture
async def setup(hass, hass_client_no_auth):
    entry = MockConfigEntry(domain=DOMAIN, version=2, entry_id="kindle_test", data={"passphrase": PASS})
    entry.add_to_hass(hass)
    assert await async_setup_component(hass, DOMAIN, {})
    await hass.async_block_till_done()
    client = await hass_client_no_auth()
    rt = hass.data[DOMAIN]["server"].entries[entry.entry_id].runtime
    return client, device(client, PASS), rt


async def test_hello_ok_returns_config(setup):
    _, dev, rt = setup
    status, body, _ = await dev.hello()
    assert status == 200 and body["contract"] == 2
    assert "brightness" in body["config"]["enabled"] and "ssid" not in body["config"]["enabled"]


async def test_wrong_token_401_then_lockout_429(setup):
    client, dev, _ = setup
    bad = device(client, "nope")
    for _ in range(10):
        assert (await bad.hello())[0] == 401
    assert (await bad.hello())[0] == 429


async def test_token_normalization_accepted(setup):
    client, _, _ = setup
    for tok in (PASS.upper(), PASS.replace("-", " "), f"  {PASS} "):
        assert (await device(client, tok).hello())[0] == 200


async def test_missing_header_401(setup):
    client, _, _ = setup
    assert (await client.post(f"{BASE}/hello", json={})).status == 401


async def test_bad_device_header_400(setup):
    client, _, _ = setup
    for bad in (None, "", "nope", DEV.upper(), DEV + "0"):
        status, body, _ = await device(client, PASS, bad).hello()
        assert (status, body["error"]) == (400, "bad_device_id")


async def test_binds_on_first_request(hass, setup):
    client, dev, rt = setup
    entry = hass.config_entries.async_get_entry("kindle_test")
    assert "device_id" not in entry.data
    assert (await dev.hello())[0] == 200
    assert entry.data["device_id"] == DEV and entry.unique_id == DEV
    await hass.async_block_till_done()
    assert hass.data[DOMAIN]["server"].entries["kindle_test"].runtime is rt  # binding did not reload
    assert (await dev.send_state({}))[0] == 200


async def test_other_device_409_after_binding(setup):
    client, dev, _ = setup
    await dev.hello()
    status, body, _ = await device(client, PASS, OTHER).hello()
    assert (status, body["error"]) == (409, "device_mismatch")
    assert (await dev.hello())[0] == 200


async def test_device_bound_elsewhere_409(hass, setup):
    client, _, _ = setup
    MockConfigEntry(domain=DOMAIN, version=2, data={"passphrase": "other-pass-word-here", "device_id": OTHER},
                    unique_id=OTHER).add_to_hass(hass)
    await hass.config_entries.async_setup(hass.config_entries.async_entries(DOMAIN)[-1].entry_id)
    status, body, _ = await device(client, PASS, OTHER).hello()
    assert (status, body["error"]) == (409, "device_mismatch")
    assert "device_id" not in hass.config_entries.async_get_entry("kindle_test").data


async def test_invalid_payload_400(setup):
    _, dev, _ = setup
    h = json.loads((CONTRACT / "fixtures/invalid/hello-lock-capability.json").read_text())
    status, body, _ = await dev.hello(h)
    assert (status, body["error"]) == (400, "invalid_payload")


async def test_unsupported_contract_400(setup):
    _, dev, _ = setup
    status, body, _ = await dev.hello({"contract": 1})
    assert (status, body["error"]) == (400, "unsupported_contract")


async def test_state_before_hello_409(setup):
    status, body, _ = await setup[1].send_state({})
    assert (status, body["error"]) == (409, "hello_required")


async def test_commands_before_hello_409(setup):
    assert (await setup[1].poll_commands())[0] == 409


async def test_config_before_hello_409(setup):
    assert (await setup[1].config())[0] == 409


async def test_state_updates_and_returns_config_rev(setup):
    _, dev, _ = setup
    _, h, _ = await dev.hello()
    status, body, _ = await dev.send_state({"battery_level": 80})
    assert status == 200 and body["config_rev"] == h["config"]["config_rev"]


async def test_state_malformed_ack_400(setup):
    _, dev, _ = setup
    await dev.hello()
    for acks in ([{}], [{"ok": True}], [{"id": "c1"}], ["x"], [{"id": 1, "ok": True}]):
        status, body, _ = await dev.send_state({}, body={"time": 1, "values": {}, "acks": acks})
        assert (status, body["error"]) == (400, "invalid_payload")


async def test_commands_long_poll_returns_queued_command(setup):
    _, dev, rt = setup
    await dev.hello()
    task = asyncio.create_task(dev.poll_commands(wait=5))
    await asyncio.sleep(0.1)
    rt.queue_command("brightness", 40)
    status, body, _ = await task
    assert status == 200 and body["commands"][0]["capability"] == "brightness"
    assert body["commands"][0]["value"] == 40


async def test_commands_wait_clamped(setup):
    _, dev, _ = setup
    await dev.hello()
    loop = asyncio.get_running_loop()
    with patch.object(handlers, "MAX_WAIT_S", 0.4):
        for w, held in (("-5", False), ("0", False), ("abc", False), ("nan", False), ("", False),
                        ("9999", True), ("inf", True)):
            t0 = loop.time()
            status, body, _ = await asyncio.wait_for(dev.call("GET", "commands", query={"wait": w}), 3)
            dt = loop.time() - t0
            assert status == 200 and body["commands"] == []
            assert (0.35 <= dt < 1.5) if held else dt < 0.3, (w, dt)


async def test_surrogate_token_is_401_and_counts(hass, setup):
    # HA's own auth middleware chokes on a raw 0xFF Bearer byte before any view runs (jwt decode),
    # so the core is exercised directly with the str aiohttp would hand it (surrogateescape).
    panel = hass.data[DOMAIN]["server"]
    req = Request("POST", "hello", "1.2.3.4", {"Authorization": "Bearer \udcff"})
    for _ in range(10):
        assert (await panel.handle(req))[0] == 401
    assert (await panel.handle(req))[0] == 429


async def _hello_mut(dev, mutate):
    h = json.loads((CONTRACT / "fixtures" / "valid" / "hello-ey21.json").read_text())
    mutate(h)
    return (await dev.hello(h))[0]


async def test_hello_rejects_min_gt_max_and_long_strings(setup):
    _, dev, _ = setup
    assert await _hello_mut(dev, lambda h: h["capabilities"].__setitem__(
        0, {"id": "brightness", "min": 50, "max": 10})) == 400
    for key in ("name", "manufacturer", "model", "sw_version", "hw_version", "mac"):
        assert await _hello_mut(dev, lambda h, k=key: h["device"].__setitem__(k, "x" * 201)) == 400
    assert await _hello_mut(dev, lambda h: h.__setitem__("agent_version", "x" * 201)) == 400
    assert await _hello_mut(dev, lambda h: h["device"].__setitem__("name", "x" * 200)) == 200


async def test_responses_are_compact_fixed_order(setup):
    client, dev, rt = setup
    _, h, raw = await dev.hello()
    assert raw == json.dumps(h, separators=(",", ":"))
    assert list(h) == ["contract", "heartbeat_s", "poll_wait_s", "config"]
    assert list(h["config"]) == ["config_rev", "enabled", "interval_s"]
    _, s, raw = await dev.send_state({"battery_level": 1})
    assert raw == json.dumps(s, separators=(",", ":")) and list(s) == ["config_rev"]
    rt.queue_command("brightness", 40)
    _, c, raw = await dev.poll_commands()
    assert raw == json.dumps(c, separators=(",", ":"))
    assert list(c) == ["config_rev", "commands"]
    assert list(c["commands"][0]) == ["id", "capability", "value", "issued_at"]
    _, cf, raw = await dev.config()
    assert raw == json.dumps(cf, separators=(",", ":"))
    assert list(cf) == ["config_rev", "enabled", "interval_s"]


async def test_concurrent_polls_newer_wins(setup):
    _, dev, rt = setup
    await dev.hello()
    t1 = asyncio.create_task(dev.poll_commands(wait=5))
    await asyncio.sleep(0.1)
    t2 = asyncio.create_task(dev.poll_commands(wait=5))
    await asyncio.sleep(0.1)
    rt.queue_command("brightness", 10)
    assert (await t1)[1]["commands"] == []
    assert (await t2)[1]["commands"][0]["value"] == 10


async def test_config_endpoint(setup):
    _, dev, _ = setup
    _, h, _ = await dev.hello()
    status, cf, _ = await dev.config()
    assert status == 200 and cf == h["config"]


async def test_error_precedence(setup):
    client, dev, _ = setup
    bad = device(client, "bad", None)
    assert (await bad.hello())[0] == 401  # token before device header
    assert (await device(client, PASS, "x").hello())[0] == 400  # header before binding
    assert (await dev.hello({"contract": 1}))[1]["error"] == "unsupported_contract"
    assert (await device(client, PASS, OTHER).hello())[0] == 409  # mismatch before contract/schema
    await dev.hello()
    # state before hello on a restored runtime, with an invalid body too
    rt = setup[2]
    rt.restore(list(rt.declared.values()))
    status, body, _ = await dev.send_state({}, body={"junk": 1})
    assert (status, body["error"]) == (409, "hello_required")
    for _ in range(10):
        await bad.hello()
    assert (await dev.hello())[0] == 429  # locked IP, valid token


async def test_command_value_formatting(setup):
    _, dev, rt = setup
    await dev.hello()
    rt.queue_command("brightness", 0.00001)
    _, _, raw = await dev.poll_commands()
    assert '"value":0,' in raw
    rt.queue_command("brightness", 12.345)
    _, _, raw = await dev.poll_commands()
    assert "e" not in raw.split('"value":')[1].split(",")[0].lower()


async def test_x_forwarded_for_ignored(hass, setup):
    req = Request("POST", "hello", "1.2.3.4", {"Authorization": "Bearer wrong", "X-Forwarded-For": "9.9.9.9"})
    with patch.object(Lockout, "record_failure") as spy:
        assert (await hass.data[DOMAIN]["server"].handle(req))[0] == 401
    spy.assert_called_once_with("1.2.3.4")


HUGE = 10**400


async def test_huge_ints_rejected_cleanly(setup):
    _, dev, _ = setup
    for k in ("min", "max"):
        h = {"contract": 2, "agent_version": "1", "capabilities": [{"id": "brightness", k: HUGE}],
             "device": {"name": "a", "manufacturer": "b", "model": "c", "sw_version": "d"}}
        assert (await dev.hello(h))[0] == 400
    await dev.hello()
    assert (await dev.send_state({"brightness": HUGE}))[0] == 400
    assert (await dev.send_state({"brightness": 5}))[0] == 200


@pytest.mark.parametrize("t,status", [(-1, 400), (4102444801, 400), (HUGE, 400),
                                      (0, 200), (4102444800, 200)])
async def test_state_time_bounds(setup, t, status):
    _, dev, _ = setup
    await dev.hello()
    assert (await dev.send_state(body={"time": t, "values": {}, "acks": []}))[0] == status


def _hello_with(**cap):
    return {"contract": 2, "agent_version": "1", "capabilities": [{"id": "brightness", **cap}],
            "device": {"name": "a", "manufacturer": "b", "model": "c", "sw_version": "d"}}


@pytest.mark.parametrize("n,status", [(2**1024 - 1, 400), (2**1024 - 2**970, 400), (2**1023, 200)])
async def test_float_boundary_ints(setup, n, status):
    _, dev, _ = setup
    for k in ("min", "max"):
        assert (await dev.hello(_hello_with(**{k: n})))[0] == status
    await dev.hello()
    assert (await dev.send_state({"brightness": n}))[0] == status
    assert (await dev.send_state({"brightness": 5}))[0] == 200


async def test_bad_token_logs_warning_without_secret(setup, caplog):
    client, _, _ = setup
    caplog.set_level("DEBUG", logger="custom_components.panel_control")
    assert (await device(client, "secret-bad-token").hello())[0] == 401
    assert "Unauthorized request" in caplog.text
    assert "secret-bad-token" not in caplog.text and PASS not in caplog.text


async def test_first_contact_logs_bind_info(setup, caplog):
    _, dev, _ = setup
    caplog.set_level("INFO", logger="custom_components.panel_control")
    assert (await dev.hello())[0] == 200
    assert any(r.levelname == "INFO" and "bound to device" in r.getMessage() for r in caplog.records)
    assert PASS not in caplog.text


async def test_hello_without_device_name_falls_back_to_model(hass, setup):
    _, dev, _ = setup
    h = json.loads((CONTRACT / "fixtures" / "valid" / "hello-ey21.json").read_text())
    del h["device"]["name"]
    assert (await dev.hello(h))[0] == 200
    await hass.async_block_till_done()
    d = dr.async_get(hass).async_get_device_by_identifier((DOMAIN, "kindle_test"), "kindle_test")
    assert d.name == h["device"]["model"]
