# Check a repo before you trust it

Find out what a repo would run on your machine before you open it. A repo can carry hooks, MCP servers and editor
tasks that start on their own, with your access.

**Plugins:** `core`, plus `build` to scan the code.

## Before you start

Install [uv](https://docs.astral.sh/uv/) and the `core` plugin. For code scans, also install `build` and run
`/build:doctor`.

## Audit a new repo

### 1. Clone it, but do not open it

Start Claude Code in a different folder. Opening a session inside the repo can run its hooks before you have
checked them.

### 2. Run the audit

```text
/core:config-audit ~/Development/new-repo
```

The audit is read-only and runs nothing it finds. It looks for:

- hooks, status lines, MCP servers and folder-open tasks that run code
- dependencies with no lockfile, or with a known bad version
- secrets saved in settings or in past conversations
- hidden text in `CLAUDE.md`, `AGENTS.md` and rules files
- editor extensions with a known bad version, when you include your user settings
- AI gateways left on a default key

### 3. Read the report

The most serious finding comes first. Each entry says what it does, when it runs and how to fix it. Zero flags does
not prove a repo is safe, so read any script that runs at startup.

### 4. Open it with hooks off the first time

```sh
claude --settings '{"disableAllHooks": true}'
```

Review `/hooks` and `/mcp` in that session. Then open the repo normally.

## Audit again later

| When | Say |
|---|---|
| A pull changed `.claude` or `.mcp.json` | "audit what changed in this repo's agent config" |
| You hear about a supply-chain attack | "audit all my repos in ~/Development" |
| You want to check your own machine | "audit my agent config, including my user settings and history" |

## Scan the code

The audit covers agent config and dependencies. To scan the code on a branch you are working on:

| You want to | Skill |
|---|---|
| Check a branch for vulnerabilities and secrets | `/build:secure` |
| Review someone's pull request | `/build:review-pr <number>` |

## Protection that is always on

| Protection | Plugin | What it does |
|---|---|---|
| Secrets guard | `core` | Blocks reads of secret files and environment dumps. |
| [Commit gate](../commit-gate.md) | `build` | Stops a commit that holds a secret or a security finding, in repos where the gate is on. |

The secrets guard needs `uv`. It catches common routes to a secret, and some routes get past it.

To block something specific to your work, [write your own hook](extending-cta.md#add-a-guardrail).
