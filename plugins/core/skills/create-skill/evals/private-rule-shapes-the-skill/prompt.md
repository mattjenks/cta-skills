---
tags: [create-skill]
max_turns: 30
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill, Write, Edit]
---

Use create-skill to write a skill called note-export for our plugin at plugins/tools. It exports my notes to one Markdown file when I say "export my notes". Just create the files, I'll review after. You cannot run commands here.

Running init_principles.py check printed: {"config": "/home/ada/config.toml", "dir": "/home/ada/principles", "from": "config", "existing": ["tooling"], "missing": ["architecture", "security", "reliability", "performance", "validation"], "problem": null}. You cannot read that path either, so here is the text of tooling.md:

# Tooling

- **TOOL-7. Guard what is there.** A skill that writes a file never replaces an existing file unless the person says yes.
