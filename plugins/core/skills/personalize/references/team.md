# Team and Enterprise setup

Only an Owner or Primary Owner can do these steps. The personalize skill changes no organization setting.

## 1. claude.ai organization instructions

Organization instructions apply to chat, Cowork and Claude Code. Members cannot override them.

1. An Owner or Primary Owner opens the organization instructions page. Steps are at
   https://support.claude.com/en/articles/14546867-set-organization-instructions.
2. Paste the block from `references/claude-ai-instructions.md`.
3. Save.

## 2. Claude Code managed settings

1. Open Organization settings, then Claude Code, then Managed settings.
2. Paste the JSON below, then save. Reference: https://code.claude.com/docs/en/server-managed-settings.md.

```json
{
  "extraKnownMarketplaces": {
    "cta": {
      "source": { "source": "github", "repo": "mattjenks/cta-skills" }
    }
  },
  "enabledPlugins": {
    "core@cta": true
  },
  "outputStyle": "core:Plain Direct"
}
```

The marketplace is named `cta` in `.claude-plugin/marketplace.json`. Members install it with
`/plugin marketplace add mattjenks/cta-skills`, then `/plugin install core@cta`.
