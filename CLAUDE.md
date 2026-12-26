# CTA skills

Claude Code plugins, one folder each under `plugins/`. How to run the tests and make a commit is in `README.md`.

## Keep the documentation current

Update the docs in the same pull request as any change a user would notice: a skill, command, setting,
requirement, schedule or default.

| Changed | Update |
|---|---|
| A skill added, renamed, removed or given a new purpose | `docs/skills.md`, and each page in `docs/use-cases/` that names it |
| A new way to use the skills | A page in `docs/use-cases/`, and the use case table and section in `README.md` |
| A setting | The plugin's `README.md`, or `docs/configuration.md` for `core` and `inventory` |
| Plugin behavior | The plugin's `README.md` |
| The commit gate or waivers | `docs/commit-gate.md` |
| The telemetry stack | `telemetry/README.md`, and `docs/use-cases/telemetry.md` when a step changes |

- **Accurate:** check each command, path, setting and default against the code before you write it.
- **Concise:** state each fact in one place and link to it. Delete text that is no longer true.
- **For the reader:** lead with what they want to do. Put detail in the reference pages.
- Write no CTA version numbers in the docs.
