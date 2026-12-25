---
tags: [review]
max_turns: 6
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Do the code review of this branch of a pantry app. You cannot run commands or dispatch a subagent here, so act as the reviewer yourself and list your findings, each with its grade. It is a Normal change. The tests pass, the scan is clean and no SKILL.md changed.

The plan's section reads:

```
## Global Constraints

- KEEP-1: A column or field that holds a measured value names its unit, so stored data is not misread later.
- TONE-1 (added by the plan): Messages shown to people never use an exclamation mark.
```

The design's section reads:

```
## Principles applied

- KEEP-1 (a measured value names its unit, so stored data is not misread later): the export file says what its weights are measured in.

Set aside:

- NET-1 (the app works with no internet connection): the barcode lookup needs the network. The owner decided this.
```

The diff:

```python
# pantry.py
+HEADER = ["item", "weight"]
+
+def export(items: list[dict], out) -> None:
+    writer = csv.writer(out)
+    writer.writerow(HEADER)
+    writer.writerows([item["name"], item["grams"]] for item in items)
+
+def saved_message(count: int) -> str:
+    return f"Saved {count} items!"
+
+def barcode_name(code: str) -> str:
+    with urllib.request.urlopen(f"https://barcodes.example.test/{code}", timeout=5) as reply:
+        return reply.read().decode()
```
