# Configuration

Your settings live outside this repo, in `~/.config/cta/config.toml`. Set the `CTA_CONFIG` environment variable
to use another file. CTA expands `~` in paths and uses them as written.

`/core:init-kb` and `/core:init-principles` write their own settings for you. Add the rest by hand.

## Example

```toml
persona = "~/notes/personas/me.md"     # persona file; omit for the bundled default ("CTA")
context = ["~/notes/BOUNDARIES.md"]    # files loaded at session start, in order
kb = "~/notes"                         # knowledge base

[projects]
"~/Development/my-app" = "my-app"      # repo path = project slug

[owner]
email = "you@example.com"              # where the digest and the weekly report go

[principles]
dir = "~/notes/principles"               # optional: your principles files

[notify]
min_turn_seconds = 300

[telemetry]
backup_dir = "~/Backups/cta-telemetry"
```

If the file is missing or unreadable, CTA starts with the default persona and a one-line note.

## Core settings

| Key | Default | Meaning |
|---|---|---|
| `persona` | bundled `default` | Persona file injected at session start. If it is missing, CTA prints `[cta] missing: <path>` and uses the bundled default. |
| `context` | `[]` | Files injected after the persona, in order. A missing one is reported as `[cta] missing: <path>`. |
| `kb` | unset | Your knowledge-base repo. The planning and build skills write their documents in it, and `learn:kb-audit` checks it. |
| `[projects]` | `{}` | Repo path to slug table. The build skills use it to find a repo's project folder. The learn report scans each listed repo for broken skills and stale rules. |
| `[owner] email` | unset | The address for the digest and the weekly report. `[learn.delivery] to` is the fallback. |
| `[notify] min_turn_seconds` | `300` | Minimum turn length before a desktop notification; `0` notifies on every turn. |
| `[telemetry] backup_dir` | unset | Destination of the nightly telemetry backup; the backup exits 1 while it is unset. |
| `[principles] dir` | unset | Folder of your principles files, one Markdown file per subject. Its weighted topics score articles, and the plan, build and `create-skill` skills use its rules. Skipped when unset. |

## Plugin settings

Each plugin's settings are described in its own README.

| Section | Described in |
|---|---|
| `[monitor] watch`, `[monitor.newsletters]` | [monitor](../plugins/monitor/README.md#config) |
| `[learn]`, `[learn.kb_audit]`, `[learn.delivery]` | [learn](../plugins/learn/README.md#config) |
| `[logistics]` | [logistics](../plugins/logistics/README.md#config) |
| `[orders]` | [orders](../plugins/orders/README.md#config) |
| `[contacts]` | [contacts](../plugins/contacts/README.md#config) |
| `[fabrication]` | [fabrication](../plugins/fabrication/README.md#config) |
| `[research]` | [research](../plugins/research/README.md#database) |

`inventory` has no README, so its settings are here:

| Key | Default | Meaning |
|---|---|---|
| `[inventory] dir` | `~/.local/share/cta/inventory` | Folder that holds `inventory.db`. Absolute, `~` expanded, no `..`. |
| `[inventory] receipt_window_hours` | `48` | Hours after delivery before an item you have not marked received is listed as not received. |
| `[purchases] tags` | `personal`, `business`, `3d-printing`, `household` | Tags you can put on orders. Lowercase letters, digits and hyphens, at most 16 tags. |
| `[purchases.store_tags]` | `{}` | Store name to tag list, such as `"Example Store" = ["household"]`. |
