# panel-control / ha-control

Home Assistant integration (`panel_control`) that exposes a wall-panel device (first: Kindle Paperwhite 1, EY21) as a device with controls (frontlight, keep awake, refresh screen) and sensors (battery, memory, storage, Wi-Fi, ...). It only knows the [contract](https://github.com/panel-control/contract), never a device model. Clients: [client-kindle](https://github.com/panel-control/client-kindle). Overall picture: [vision](https://github.com/panel-control/homeassistant-panel/blob/main/docs/vision.md).

How it works: the device only makes outbound requests. It says hello (declared capabilities), pushes state on change and on a heartbeat, and long-polls for commands. HA never connects to the device. Entities are created from what the device declares and the user enables. Integration details: [custom_components/panel_control/README.md](custom_components/panel_control/README.md).

## Install (HACS)

HACS -> menu (top right) -> Custom repositories -> `https://github.com/panel-control/ha-control`, type Integration -> Add -> open "Panel Control" -> Download -> restart Home Assistant. Then Settings -> Devices & services -> Add integration -> "Panel Control" -> note the base URL and 4-word passphrase for the client.

Without HACS: copy `custom_components/panel_control` into `<HA config>/custom_components/` and restart.

Release: bump `version` in `custom_components/panel_control/manifest.json`, commit, push, `gh release create vX.Y.Z --generate-notes`.

## Develop

- Tests: `uv venv --python 3.14 .venv && uv pip install --python .venv/bin/python pytest-homeassistant-custom-component jsonschema -e ../client-reference`, then `.venv/bin/python -m pytest -q`. The simulated device in the tests is `SimClient` from [client-reference](https://github.com/panel-control/client-reference) (`git@github.com:panel-control/client-reference.git`); until it is installable from git, check it out next to this repo as `../client-reference`.
- `sh build.sh` -> `dist/custom_components/panel_control/` and `dist/panel_control.zip` (deterministic, git-ignored).
- Interim dev Home Assistant (uses the venv, config in git-ignored `.dev-ha/`, installs the build output): `sh dev-ha.sh start|restart|stop|status|reset|logs`; `.venv/bin/python dev_ha.py pair` adds the integration and prints the client's `url=`/`token=` lines, `... states` lists entities, `... call light.turn_on '{"entity_id":"light.kindle_frontlight","brightness":128}'` calls a service, `... enable|disable cpu_load ...` toggles entities. Login `admin` / `admin` (`DEV_HA_PASS` overrides). It listens on the LAN so a device can reach it: stop it when unused. First start installs HA's requirements into the venv (`dev_ha_deps.py`); two voice packages without a Python 3.14 wheel are stubbed in `dev-stubs/` (dev only). `dev-ha.sh start` ends with `web UI backend ok`.

## Contract

The wire contract and the golden fixtures are vendored from [panel-control/contract](https://github.com/panel-control/contract) into `contract/` at the tag in `contract.version`. Update with `sh sync-contract.sh` after changing the tag, verify with `sh sync-contract.sh --check`. Never edit `contract/` here.

The protocol core (auth, lockout, validation, runtime, passphrase, catalog, wordlist) is vendored from [panel-control/server-reference](https://github.com/panel-control/server-reference) into `custom_components/panel_control/core/` at the tag in `core.version`. Update with `sh sync-core.sh`, verify with `sh sync-core.sh --check` (`CORE_SRC=<path>` for a local clone). Never edit `core/` here; this integration only implements the HA glue (views adapter, config flow, entities, Store, dispatcher, `HAHost` in `__init__.py`).
