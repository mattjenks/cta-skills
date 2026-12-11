---
name: personalize
description: Use when the user asks to "personalize Claude", "set up Plain Direct", "set my output style", or "help someone set up the same Claude style". Sets the Plain Direct output style in Claude Code settings, then prints the claude.ai instructions and steps to paste them.
---

# Personalize

Sets the Plain Direct output style (`core:Plain Direct`) in Claude Code, and gives the user the matching
claude.ai instructions. Commands below are `uv run --script "${CLAUDE_SKILL_DIR}/scripts/personalize.py"`,
called `personalize.py` here. The script edits the settings file and prints JSON.

## Procedure

1. **Apply.** Run `personalize.py apply` without asking first. It sets only `outputStyle` in the user settings
   file (`~/.claude/settings.json`, or `$CLAUDE_CONFIG_DIR/settings.json` when that is set), backs up an
   existing file, and writes nothing when the style is already set.
2. **Report in one or two lines.** Say old to new and the backup path, or say it was already set.
   If `shadow` is not empty, say a user-level copy of the style exists and both show in the picker.
   If the script exits 2, show its message and stop.
3. **Say when it applies.** The style applies from the next new session.
4. **Print the claude.ai steps.** Open Claude, click your initials at the lower left, then Settings, Your
   Claude, Instructions. Replace the text with the block, then Save. After the steps, print the block
   verbatim from `references/claude-ai-instructions.md`.
5. **Mention teams in one line.** For a whole team, an Owner follows `references/team.md`. Print that file
   only if the user asks or mentions a team or organization.

## Rules

- Never write `~/.claude/CLAUDE.md`.
- Never change organization settings.
- Never touch a user-level style file the script reports in `shadow`.
- Do not edit `settings.json` by hand; use `personalize.py apply`.

## Resources

- `references/claude-ai-instructions.md`: the block to paste into claude.ai. Read it at step 4.
- `references/team.md`: Owner steps for Team and Enterprise. Read it only when asked.
