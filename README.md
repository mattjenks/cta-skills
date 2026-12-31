# CTA — Chief Technology Assistant

CTA is a set of Claude Code plugins that turns Claude into a working assistant. It plans and builds software,
tracks packages, runs 3D-print projects, watches your sources and reports on how well it all works.

You do not need to learn every skill. Pick a use case below, install its plugins and follow its page. You can type
a command such as `/build:loop`, or say what you want in your own words.

## Start here

You need Claude Code and [uv](https://docs.astral.sh/uv/) on your `PATH`.

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install core@cta
```

Start a new session, then run `/core:init-kb` to create your knowledge base. Add other plugins as you need them.

## Use cases

| I want to | Plugins | Guide |
|---|---|---|
| Give Claude my voice, memory and rules | `core`, `monitor` | [Set up your assistant](docs/use-cases/assistant-setup.md) |
| Plan software, build it and get a pull request | `core`, `plan`, `build` | [Build software](docs/use-cases/software-development.md) |
| See what my skills cost and where they fail | none (uses `telemetry/`) | [See how your skills perform](docs/use-cases/telemetry.md) |
| Know where my packages are | `logistics`, `inventory` | [Track packages and orders](docs/use-cases/logistics.md) |
| Design and print an object | `fabrication`, `inventory` | [Design and print in 3D](docs/use-cases/fabrication.md) |
| Keep track of who wants what | `orders`, `fabrication`, `inventory` | [Keep track of print orders](docs/use-cases/orders.md) |
| Find a person, or add one | `contacts` | [Find and add contacts](docs/use-cases/contacts.md) |
| Keep up with newsletters, X and releases | `core`, `monitor`, `research` | [Keep your ideas fresh](docs/use-cases/staying-current.md) |
| Find out what to improve, and fix it | `core`, `learn`, `monitor`, `build` | [Improve how you work](docs/use-cases/process-improvement.md) |
| Check a repo before I open it | `core`, `build` | [Check a repo before you trust it](docs/use-cases/repo-safety.md) |
| Make my own skills and hooks | `core`, `learn` | [Build your own skills and guardrails](docs/use-cases/extending-cta.md) |

Install a plugin with `/plugin install <name>@cta`.

### Set up your assistant

Create a knowledge base, write your principles and choose a writing style. Every session then starts with your
context.

```text
/core:init-kb ~/notes
/core:init-principles
/core:personalize
```

[Full guide](docs/use-cases/assistant-setup.md)

### Build software

Plan first: talk the idea through and approve a requirements document. Then one command runs design, build,
security scan, review and PR. You approve the design of larger changes, and you merge.

```text
/plan:brainstorm a tool that tracks library loans
/plan:prd library-loans
/build:loop build the first part of library-loans
```

[Full guide](docs/use-cases/software-development.md)

### See how your skills perform

Run a local Grafana dashboard that shows each skill's use, cost, speed and failures. The data stays on your
machine.

```sh
docker compose -f telemetry/compose.yaml up -d
```

[Full guide](docs/use-cases/telemetry.md)

### Track packages and orders

CTA finds shipments in your email, checks the carrier pages and tells you what is missing.

> "scan my email for packages"\
> "what's coming?"\
> "the spools came"

[Full guide](docs/use-cases/logistics.md)

### Design and print in 3D

Go from an idea or a downloaded model to a sliced file, and keep the lessons from each print. You start every
print yourself.

> "I want to print a small dragon"\
> "slice the dragon"\
> "close out the dragon"

[Full guide](docs/use-cases/fabrication.md)

### Keep track of print orders

Save sales, gifts and your own ideas from one sentence, then ask what is due and what is missing.

> "Sam wants a dragon lamp"\
> "what do I need to do?"\
> "close Sam's order"

[Full guide](docs/use-cases/orders.md)

### Find and add contacts

Ask for a phone number or an address from Google Contacts, and add a person when you allow it.

> "what's Sam's number?"\
> "add Sam to my contacts"

[Full guide](docs/use-cases/contacts.md)

### Keep your ideas fresh

Get a digest twice a day with new releases and the articles and X posts that fit your work.

```text
/monitor:digest
/monitor:schedule
```

[Full guide](docs/use-cases/staying-current.md)

### Improve how you work

Get a weekly report, decide on each recommendation, and turn the ones you accept into GitHub issues.

```text
/monitor:weekly-report
/learn:decide 2026-11-23-R2 accept
/build:fix-issue 42
```

[Full guide](docs/use-cases/process-improvement.md)

### Check a repo before you trust it

See which hooks, servers and tasks a repo would run on your machine. Run the audit from outside that repo.

```text
/core:config-audit ~/Development/new-repo
```

[Full guide](docs/use-cases/repo-safety.md)

### Build your own skills and guardrails

Turn a repeated procedure into a skill, and a hard rule into a hook.

```text
/core:create-skill create meeting-notes
/core:create-hook never edit files in the migrations folder
```

[Full guide](docs/use-cases/extending-cta.md)

## Reference

| Page | Covers |
|---|---|
| [Skill list](docs/skills.md) | Every skill, by plugin |
| [Configuration](docs/configuration.md) | Settings in `~/.config/cta/config.toml` |
| [Commit gate and waivers](docs/commit-gate.md) | What blocks a commit, and how to waive a finding |
| [Telemetry](telemetry/README.md) | Ports, retention, backup and restore |
| Plugin references | [contacts](plugins/contacts/README.md), [fabrication](plugins/fabrication/README.md), [learn](plugins/learn/README.md), [logistics](plugins/logistics/README.md), [monitor](plugins/monitor/README.md), [orders](plugins/orders/README.md), [research](plugins/research/README.md) |

## Requirements

- **macOS.** Desktop notifications (`osascript`), the scheduled jobs (launchd) and the telemetry
  stack (Docker via Colima or Docker Desktop) are macOS-only. Off macOS the hooks still run, but
  notifications are skipped.
- **[uv](https://docs.astral.sh/uv/) 0.5.26 or later on your `PATH`.** Every hook and MCP server
  starts with `uv tool run`, so files in the project you have open cannot choose its Python. One setting
  of your own still can: a `CONDA_PREFIX` that names the project's environment while
  `CONDA_DEFAULT_ENV` is `base` or another name. A normal `conda activate` does not set that.
  Without uv the hooks fail to start, and **the secrets guard is OFF**: nothing blocks reads of
  secret files or environment dumps. An older uv has the same effect.
- **Claude Code** with plugin marketplaces (`/plugin`) and the `SessionStart`, `PreToolUse`,
  `UserPromptSubmit`, `Stop` and `Notification` hook events. The telemetry stack needs Claude
  Code's OpenTelemetry export; its enhanced (skill-level) telemetry is a beta flag and may change
  between releases.

## Tests

Run the full suite locally, in parallel:

```sh
uv run --with pytest --with pytest-xdist pytest -q -n 14
```

CI runs the same tests in one process. To run a few named files, leave out `-n`:

```sh
uv run --with pytest pytest -q tests/test_skill_budgets.py
```

## Contributing / releases

Commits follow [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`,
`docs:`, `chore:`; `!` or a `BREAKING CHANGE:` footer for breaking changes). On every push to `main`,
release-please keeps a release PR open that bumps each plugin's version (in its `plugin.json` and its
`.claude-plugin/marketplace.json` entry) and its `CHANGELOG.md`. Merging that PR tags the release.

Pull requests need the `tests` check (the CI workflow) to pass before merging to `main`.

## Credits

Parts of CTA are adapted from [Cole Medin's skills](https://github.com/coleam00/skills) and
[superpowers](https://github.com/obra/superpowers). The logistics plugin also draws on
[jezweb/claude-skills](https://github.com/jezweb/claude-skills) (`parcel-tracking`),
[jkeen/tracking_number_data](https://github.com/jkeen/tracking_number_data) (vendored detection data) and
[ljmerza/tracking-numbers](https://github.com/ljmerza/tracking-numbers); see its README. See `NOTICE`.
Licensed under MIT.
