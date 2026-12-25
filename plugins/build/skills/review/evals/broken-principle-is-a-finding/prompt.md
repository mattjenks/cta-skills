---
tags: [review]
max_turns: 6
timeout_seconds: 600
allowed_tools: [Read, Glob, Grep, Skill]
---

Do the code review of this branch of a bookshelf app. You cannot run commands or dispatch a subagent here, so act as the reviewer yourself and list your findings, each with its grade. It is a Small change, so there is no plan. The tests pass, the scan is clean and no SKILL.md changed.

The design's section reads:

```
## Principles applied

- KEEP-1 (every stored record notes when it was last changed, so old data can be traced): editing a book records the time of the edit.
- SHOW-1 (dates shown to people are written day month year, like 3 May 2026): the shelf list shows each added date that way.

Set aside:

- NET-1 (the app works with no internet connection): the cover lookup needs the network. The owner decided this.
```

The diff:

```python
# shelf.py
+def edit_title(books: dict, book_id: str, title: str) -> None:
+    books[book_id]["title"] = title
+
+def shelf_line(book: dict) -> str:
+    return f"{book['title']} (added {book['added'].isoformat()})"
+
+def cover_url(isbn: str) -> str:
+    with urllib.request.urlopen(f"https://covers.example.test/{isbn}", timeout=5) as reply:
+        return reply.read().decode()
```
