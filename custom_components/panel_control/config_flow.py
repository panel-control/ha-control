"""Config flow: generate a passphrase and show it with the URL to copy into the Kindle config."""
import ipaddress
import logging
from urllib.parse import urlparse

import voluptuous as vol

from homeassistant.components.network import async_get_source_ip
from homeassistant.config_entries import ConfigFlow, OptionsFlow
from homeassistant.core import HomeAssistant

from .core import generate_passphrase
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 8123
NO_IP_NOTE = ("The address of this Home Assistant machine could not be determined. "
              "Enter the HA machine's LAN IP in the Kindle config instead of <HA-IP>.")
NOTE = "The Kindle cannot resolve .local names, use an IP."


async def _base_url(hass: HomeAssistant) -> tuple[str, str]:
    """Return (base url, note). The Kindle only resolves IPs, so a hostname gets a note."""
    if hass.config.internal_url:
        url = hass.config.internal_url.rstrip("/")
        try:
            ipaddress.ip_address(urlparse(url).hostname or "")
            return url, ""
        except ValueError:
            return url, NOTE
    try:
        ip = await async_get_source_ip(hass)
        if not ip or ipaddress.ip_address(ip).is_loopback:
            ip = None
    except Exception:  # noqa: BLE001 - never 500 the pairing form
        ip = None
    # hass.config.api.port is set by the http component (a dependency); HTTPServer has no port attribute
    port = getattr(hass.config.api, "port", None) or DEFAULT_PORT
    if ip is None:
        return f"http://<HA-IP>:{port}", NO_IP_NOTE
    host = f"[{ip}]" if ":" in ip else ip
    return f"http://{host}:{port}", ""


class PanelControlConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 2

    def __init__(self):
        self._passphrase = generate_passphrase()

    async def async_step_user(self, user_input=None):
        if user_input is not None:
            # unbound: the first device to present this passphrase binds itself
            _LOGGER.info("Panel Control entry created (unbound until a device connects)")
            return self.async_create_entry(title="Panel Control", data={"passphrase": self._passphrase})
        base, note = await _base_url(self.hass)
        return self.async_show_form(step_id="user", description_placeholders={
            "base": base, "passphrase": self._passphrase, "url_note": note})

    @staticmethod
    def async_get_options_flow(config_entry):
        return PanelControlOptionsFlow()


class PanelControlOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input=None):
        if user_input is not None:
            self._new = generate_passphrase()
            self.hass.config_entries.async_update_entry(
                self.config_entry, data={"passphrase": self._new}, unique_id=None)  # also unbinds
            _LOGGER.info("Entry %s: passphrase regenerated, device unbound", self.config_entry.entry_id)
            return await self.async_step_done()
        return self.async_show_form(step_id="init")

    async def async_step_done(self, user_input=None):
        if user_input is not None:
            return self.async_create_entry(data=self.config_entry.options)
        return self.async_show_form(step_id="done", description_placeholders={"passphrase": self._new})
