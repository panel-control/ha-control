# CLAUDE.md

HA integration for the panel-control ecosystem (HACS). Part of the multi-repo panel-control ecosystem: vision in https://github.com/panel-control/homeassistant-panel/blob/main/docs/vision.md. The protocol core is vendored in `custom_components/panel_control/core/` from server-reference (tag in `core.version`, never edited here, update via `sh sync-core.sh`, verify with `--check`; `CORE_SRC` overrides the source); this repo only implements the HA glue. It depends only on the contract (vendored in `contract/`, never edited here, update via `sh sync-contract.sh`) and never imports another module. KISS/YAGNI.

See README.md for commands.
