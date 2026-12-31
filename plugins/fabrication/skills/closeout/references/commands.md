# Commands the closeout skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line.
`fab.py <command> --help` lists every option.

## 1. Check

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout check '2026-12-08-small-dragon'
```

Answer: `{"missing_views": ["back"], "jobs": [...], "one_shot": null, "hand_tools": null,
"accepted_missing": [], "history_incomplete": false, "defaulted_answers": [], "gallery_set": [...],
"ready": false}`. `ready` is true when every view is present or accepted, a job is linked or `job` is
accepted, and both answers are recorded.

The design's Meshy credit spend, shown with the check:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate spend --design '2026-12-08-small-dragon'
```

Answer: `{"design_id", "credits_spent", "by_status", "quotes"}`. Read only; it records nothing.

## 2. Job candidates and links

Read only. It reads the inventory and lists print jobs that match the design's name, are not linked yet and
are not printing or cancelled. No inventory database gives `"inventory": false` and an empty list.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" job candidates --design '2026-12-08-small-dragon'
```

Answer: `{"design_id", "candidates": [{"label", "date", "status", "role", "file_ref"}], "rejected": [{"label", "reason"}],
"inventory": true}`. A label with a single quote or a control character is listed in `rejected`, never linked.
Link each one with its role (`test`, `prototype`, `final`). The job value is an inventory print-job label,
never a design id. Add `--unverified` only if the owner asks for it.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" job link --design '2026-12-08-small-dragon' --job '<job-label>' --role 'final'
```

A print not yet in inventory goes to `inventory:log`. Name this sentence for the owner to give it, and write
nothing there yourself: "log a print of small dragon, 38 g of acme-pla-black on the P2S".

Optional: add a model link. Add a link only for a URL the owner typed or confirmed. Show any other URL to the owner first.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design link add '2026-12-08-small-dragon' --role 'part' --stdin-json <<'FAB_EOF'
{"url": "https://example.com/models/dragon-wing", "label": "Dragon wing"}
FAB_EOF
```

## 3. Final photos

Read only. It scans `previews/<design id>/` in the workspace for print photos not registered yet.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset candidates --design '2026-12-08-small-dragon'
```

Answer: `{"design_id", "candidates": [{"path", "kind", "view"}], "rejected": [{"path", "reason"}], "skipped": 1}`.
`skipped` counts renders. A path with a single quote or a control character is listed in `rejected`, never
registered.
Register each candidate (the path is inside the workspace, so no `--copy`):

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'final_photo' --view 'back' --path 'previews/2026-12-08-small-dragon/finished/back.jpg'
```

Fix a view later with `asset update '41' --view 'back'`. Views: `front`, `back`, `left`, `right`, `top`,
`underside`, `three_quarter`, `detail`, `none`. Required for a final set: front, back and right.

Only when the owner offers photos in Photos (they select them in Photos first):

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" photos selection --design '2026-12-08-small-dragon' --kind 'final_photo'
```

Answer: `{"design_id", "written": [{"asset_id", "path", "photos_id"}], "skipped", "failed"}`.

## 4. Final model files

Read the design's marked and unmarked 3MF files:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files show --design '2026-12-08-small-dragon'
```

Answer: `{"designs": [{"final": [{"asset_id", "path"}], "candidates": [{"asset_id", "path"}], "missing", "ready",
...}]}`. Mark only when `final` is empty. The list replaces the whole set, so name every final file at once. Paths go on stdin:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" files final --design '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"paths": ["exports/2026-12-08-small-dragon/small-dragon.3mf"]}
FAB_EOF
```

Answer: `{"design_id", "final": [{"asset_id", "path"}]}`. Exit 2: the error says why. For a 3MF with no
model or print settings, ask the owner to save the project from Bambu Studio.

## 5. Sell answer

Read the answer on record. It writes nothing:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell show --design '2026-12-08-small-dragon'
```

Answer: `{"design_id", "title", "answer", "checked_on", "note", "recheck", "changed", "license", "source_url",
"links"}`. Ask only when `answer` is `not_checked` or `recheck` is true.

Save only from the owner's reply to the question. The code is `yes`, `no` or `needs_license`; a skip runs
nothing. The reason goes on stdin, or `{}` when there is none. It replaces the earlier reason.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" sell set --design '2026-12-08-small-dragon' --answer 'no' --stdin-json <<'FAB_EOF'
{"note": "The owner's reason, in their words."}
FAB_EOF
```

## 6. Accept the gaps

Stores the views still missing, plus `job` when none is linked, as accepted. Exit 2 when nothing is missing
or the design is dropped or closed. The note is optional.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout accept '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"note": "No back photo was taken."}
FAB_EOF
```

Answer: `{"design": {...}, "accepted_missing": ["back", "job"]}`.

## 7. One-shot and hand tools

Never ask. Record what the owner has said, only the answer the owner spoke to (`yes` or `no`; `note` is optional free
text). Leave the other key out; it stays as it is:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout record '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"one_shot": "yes", "note": "First print was clean; no slicer changes."}
FAB_EOF
```

Then default the rest. Hand tools is `no`. One-shot is `yes` only when a job is linked, none has role `test`
or `prototype`, and the earliest linked job is completed in inventory. An answer the owner gave is never
changed. A closed design is allowed; a dropped one exits 2.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout default '2026-12-08-small-dragon'
```

Answer: `{"design", "one_shot", "hand_tools", "defaulted": ["one_shot", "hand_tools"], "rule"}`.
`closeout record` removes each answer it sets from `defaulted`, also after the design is closed.

## 9. Gallery export

Run it without asking when the design has a final photo. Skip it only when the owner said not to export.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" gallery export '2026-12-08-small-dragon'
```

Answer: `{"imported": 3, "already_exported": 0, "already_in_album": 0, "album": "3D Print Gallery"}`. The set
is the design's final photos only. Work-in-progress (`prototype_photo`), idea, reference and concept images
stay in the database.
One file is imported per call and each is stamped at once, so after a failure part-way a rerun resumes.

## 11. Close

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout close '2026-12-08-small-dragon'
```

Exit 2 names every missing piece: final views not accepted, no job linked and `job` not accepted, no
one-shot answer, no hand-tools answer; a dropped or closed design is refused. Fix what it names, then run it
again.

## Toy rules

`toy check` is read only. It lists the rules that apply to the design now, each with its newest result, and
`open`: the slugs still unanswered, failed, or overridden with no reason.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy check '2026-12-08-small-dragon'
```

Answer: `{"applies": true, "age": 5, "rules": [{"slug", "title", "check_text", "stage", "max_age", "result",
"note", "job_label", "recorded_at"}], "open": ["<slug>"]}`. `result` is `unanswered`, `pass`, `fail` or
`override`. `age-intent` passes once `audience` and `age_min` are set with `design update`; it is never
recorded.

Record a result only after the owner answers that rule in this conversation. A pass or a fail needs no free
text:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy record '2026-12-08-small-dragon' 'rule-slug' --result 'pass'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy record '2026-12-08-small-dragon' 'rule-slug' --result 'fail'
```

A reason, and any override, go on stdin. An override needs the owner's reason, which is never left blank:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" toy record '2026-12-08-small-dragon' 'rule-slug' --result 'override' --stdin-json <<'FAB_EOF'
{"note": "The owner's reason, in their words."}
FAB_EOF
```

Add `--job '<job-label>'` when the owner ties the answer to a linked print job. Echo each write in one line,
such as `toy:rule-slug pass (checked by you)`. Exit 2 means the rule or job does not apply: fix it or ask.

## Errors

- Exit 2, `{"error": ...}`: bad input or a refused close. Fix it or ask.
- Exit 1: a database or file failure, or Photos: osascript failed (error -1743 means the permission was
  denied), or a listing's row count did not match its COUNT header. Report the message and stop. Never retry
  in a loop.
