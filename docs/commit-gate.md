# Commit gate and waivers

The `build` plugin's commit gate scans each commit for secrets and security findings, and stops the commit when it
finds one. It turns on when a build starts and turns off after the build's PRs open. To keep it on for a repo,
track a file named `.cta/security.toml` in that repo.
When git cannot read a repository, the gate guard treats it as gated.

The gate runs as git hooks. Each gated repository points at fixed launchers in
`~/.config/cta/hooks/git/`. The launchers run the plugin folder named in `plugin-root` there.

A plugin update reaches every gated repository once a session loads it. Every gate message names the plugin
version that printed it.

To see a repository's gate without changing it, ask Claude for the gate status, or run this from the plugin
folder:

```sh
uv run --script scripts/kbwork.py gate --status --repo /path/to/repo
```

## Waivers

The gate blocks every Semgrep finding. A finding that is a decision can be waived in
`.cta/waivers.toml`, at the repo root:

```toml
[[waiver]]
rule = "example.iac.storage-default-key.storage-default-key"
paths = ["stacks/**/reports/*.tf"]
reason = "Provider-managed keys are the decision for report storage; see the design's accepted gaps."
```

- `rule` is the exact full name. `paths` may use `*` and `**`, after a literal first folder.
- The assistant proposes the entry, and you approve the edit. Commit it with the code.
- Secrets, dependency findings and skipped files always block.
- An invalid file waives nothing. The PR lists new waivers.
