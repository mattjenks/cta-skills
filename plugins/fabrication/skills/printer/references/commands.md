# Commands the printer skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in
single quotes. No command takes free text. `fab.py printer --help` lists every option. No command
here reaches the printer except `discover` (a network listen) and `add` (one certificate check);
live reads use the tools below.

## Set up

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer discover
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer add --name '<Name>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer add --name '<Name>' --fingerprint '<fingerprint>'
```

`discover` answers `printers`: `name`, `model`, `firmware`, `mode`, `pinned`, `name_ok`; it listens
15 seconds by default. `add` without `--fingerprint` answers `name`, `model`, `issuer`,
`fingerprint` and saves nothing. Show the issuer and fingerprint, wait for the owner's yes, then run
it again with `--fingerprint` set to the fingerprint it printed. It answers `saved`.

## Pinned printers

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer remove --name '<Name>'
```

`list` answers `name`, `model` and `pinned_at` per printer. `remove` answers `removed`.

## Compare

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer profile 'N7'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer profile 'N10'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" printer profile '<Name>'
```

The argument is `N7` or `N10` or a configured printer name. The answer has `model`, `name` and
`fields`; each field is `value`, `source`, `checked`, `confidence` (`confirmed`, `reported` or
`open`). `open` means `value` is `null` and `note` says what is unknown.

## Live reads: the three tools

| Tool | Answers |
|---|---|
| `printer_status` | state, job, progress, minutes left, layer, temperatures, `print_error`, `hms`, firmware |
| `printer_ams` | `units` (humidity, temperature, `slots`) and `external` spools |
| `printer_nozzle` | `nozzles` (size, flow, material), `inventory_mm`, `match` |

Input for each: `{"printer": "<Name>"}` for one printer, or `{"printer": "all"}` for every pinned
one. The answer is `printers`, one record each, with `reachable`. When `reachable` is false the
record has an `error` message: say it as written. A slot's `status` is `rfid`, `user`, `unknown` or
`empty`; `rfid` means the tag was read, `user` means the material was set by hand. Each `hms` entry
holds a `code` and a `url`; the link pattern is unverified, so say so.

## Reading the answer

Exit 2 is a refused value: a name the pin cannot store, an unsupported model, a certificate that is
not the one confirmed, a printer not heard, or an unknown profile key. Exit 1 is a failure to read
or write the printer configuration. Both come as `{"error": ...}` on stderr.
