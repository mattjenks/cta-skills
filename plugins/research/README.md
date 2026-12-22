# research

Keeps the articles worth reading in a local database, so a picked article stays listed until you mark it read.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install research@cta
```

## Requirements

- `uv` on your `PATH`; the script runs as `uv run --script`. Standard library only.

## Database

`~/.local/share/cta/research/research.db`, in a folder only you can read (mode 700). Set another folder with
`CTA_RESEARCH_DIR`, or in `~/.config/cta/config.toml` (absolute, `~` expanded, no `..`):

```toml
[research]
dir = "~/notes/research"
```

The nightly telemetry backup copies the database to `research/research-<day>.db`.

## Script

```text
research.py add --file PATH [--out PATH]
research.py known --out PATH
```

- `add` stores every article in a `cta.research.articles` file, all or none. It never changes a stored row.
- `known` writes the keys of every stored article, whatever its status, so a source step can skip them.

An article's status is `unread`, `read` or `deleted`. Exit codes: 0 done, 1 database failure, 2 bad input.
