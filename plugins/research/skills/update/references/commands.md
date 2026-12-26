# Commands the update skill runs

Every argument value is in single quotes. These are the only commands this skill runs.

## Find

`match` prints `{"kind": "title"|"words"|"none", "groups": [...]}` with `id`, `title` and `status`.
Always write `--` before the words. `--deleted` goes before the `--`, and includes deleted articles.
Run it once, on the article's words as the owner said them: the script handles filler.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" match -- 'agent memory'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" match --deleted -- 'agent memory'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --status 'unread'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" show '12'
```

## Status

`mark` and `delete` take one or more ids. They change every id given, or none.
They print `{"articles": [{"id", "title", "status"}]}`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" mark read '12' '14'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" mark unread '12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" delete '12'
```

## Suggested rule

`decide` sets the status of an article's suggested rule and prints `{"id", "title", "rule_status"}`. The same
status twice is fine. An article with no suggestion exits 2.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" decide accepted '12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" decide declined '12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" decide open '12'
```

## Edit one field

Make the value file with the Write tool. It holds the new value and nothing else. `edit` prints the full row.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" edit '12' --field 'title' --value-file '<path>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" edit '12' --field 'url' --value-file '<path>'
```

A `url` must be an https link. The old link stays known, so the article is not added again.

`mail_from` is the sender's address and `mail_subject` the email's subject. The digest shows a Gmail search from
both, under an article linked to its email.

## As a collector (run by another skill)

Prints `{"ok": true, "shown": N}`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" shown --file '<path>'
```
