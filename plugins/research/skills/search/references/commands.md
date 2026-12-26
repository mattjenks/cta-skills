# Commands the search skill runs

Every argument value is in single quotes. These are the only commands this skill runs.

## Lists

`list` prints `{"articles": [...]}` with full rows, newest first. It never includes a deleted article.
Use the `--text='<words>'` form, so words that start with `-` stay words.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --status 'unread'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --status 'read'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --text='agent memory'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --need='retrieval' --status 'unread'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --project='example-project'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --source='Example Newsletter'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" list --since '2026-12-01' --until '2026-12-07'
```

## One article

`match` prints `{"kind": "title"|"words"|"none", "groups": [...]}` with `id`, `title` and `status`.
Always write `--` before the words. `--deleted` goes before the `--`. `show` prints one full row.
Run `match` once, on the article's words as the owner said them: the script handles filler.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" match -- 'agent memory'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" match --deleted -- 'agent memory'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" show '12'
```

## Suggested rules

`rules` prints `{"rules": [...]}`, newest first, without deleted articles. Each row has `id`, `title`, `url`,
`source`, `source_type`, `action`, `file`, `rule_id`, `text` and `status`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" rules --status 'open'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" rules --status 'declined'
```

## As a collector (run by another skill)

Each prints `{"ok": true, "out": "<path>"}`. Never open the file.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" known --out '<path>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" digest --out '<path>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" rules --out '<path>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/research.py" rule '<id>' --out '<path>'
```
