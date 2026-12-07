# Device config file (normative)

The plain-text file that tells a device agent where its host is and how to authenticate. Every device uses the same format; where the file lives is device specific (EY21: `/mnt/us/extensions/panel-control/config`). Writers (config UIs) and readers (agent runners) must both follow this page and pass `config-fixtures/`.

## Keys

| Key | Required | Meaning |
|---|---|---|
| `url` | yes | base URL of the device endpoint (`http://` or `https://`) |
| `token` | yes | the passphrase |
| `device_name` | no | display name, default empty |
| `send_serial` | no | `1` = send the device serial in hello, default off |

Unknown keys are ignored by readers and must be preserved by writers, as must comments and other lines.

## Parsing rules

1. The file is UTF-8. All `CR` characters are ignored. A leading BOM (EF BB BF) is ignored.
2. Process line by line. Trim whitespace (space, tab) around the whole line; skip empty lines, lines starting with `#` and lines without `=`.
3. Split at the first `=`. Trim whitespace around key and value (so `=` inside a token is fine; `#` only starts a comment at the line start).
4. If the value is at least 2 characters and starts and ends with `"`, remove exactly that one pair. No trimming after that.
5. Only the four keys above are read. If a key appears more than once, the last one wins (except `send_serial`, see 7).
6. Remove every trailing `/` from `url`.
7. `send_serial` is true only for the value exactly `1`; anything else is false. It is sticky: once any occurrence is exactly `1`, a later `send_serial=0` does not reset it (fixture `serial-sticky`).

## Validity

The config is valid only if, after the rules above, `url` starts with `http://` or `https://` followed by at least one character, and `token` is non-empty. Otherwise it is invalid and the agent must not start (it reports the reason). An unreadable or missing file is invalid.

## Golden fixtures

`config-fixtures/<name>.conf` is the input, `<name>.expected` the result: either the single line `invalid`, or exactly four lines `url=`, `token=`, `device_name=`, `send_serial=0|1` (in that order, value is everything after the first `=`). Names starting with `invalid-` expect `invalid`. A reader passes if it parses every `.conf` to its `.expected`.
