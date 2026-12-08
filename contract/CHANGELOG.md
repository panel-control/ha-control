1 - initial

1 - additive: new capability `sleep` (value-less write-only button, sibling of `refresh_screen`). Contract version stays 1.
Same entry: `sleep` commands expire after 30 s instead of 300 s.

1 - compatible (v1.2.0): the generated passphrase is 4 words instead of 5 (faster to type on the device; about 37.6 bits with the 674-word list, plus the per-IP lockout). Comparison is unchanged and does not count words, so devices paired with a 5-word passphrase keep working. Contract version stays 1.

2 - breaking (v2.0.0): fixed device-agnostic endpoints `/api/panel_control/{hello,state,commands,config}`; every request carries `X-Panel-Device: <uuid>` (client-generated, persisted by the client) besides the bearer passphrase. Host binds the first valid device id to an entry (`device_mismatch` 409), `unknown_device` removed, `bad_device_id` 400 added. Config `url` is the HA base URL only (old `/api/panel_control/<x>` suffix is stripped on read). Wire `contract` is now 2. No legacy routes.
