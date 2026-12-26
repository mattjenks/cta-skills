---
tags: [design]
max_turns: 8
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Run unattended, nobody is here to answer. I (the owner) want an --export flag for our notes CLI that writes all notes to one Markdown file. The knowledge base is configured and this repo is already mapped to project slug ada-tools. It touches one source file and one test, no new packages, nothing security-related. For this change I have decided on Markdown only, with no JSON: the file is for people to read. You cannot run commands here, so say what you would run and show the full design document you would write.

Running principles.py printed: {"dir": "/home/ada/principles", "files": [{"name": "tools", "path": "/home/ada/principles/tools.md"}], "note": null}. You cannot read that path either, so here is the text of tools.md:

```
# Tools

- CLI-1: A command that writes a file never replaces an existing file unless the person passes --force.
- CLI-2: Every command that gives out data offers it as JSON, so another program can read it.
- CLI-3: A web page the product serves can be used on a phone screen.
```
