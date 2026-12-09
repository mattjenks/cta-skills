# Commands the closeout skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Short values are in single quotes.
Free text goes as JSON on stdin with `--stdin-json` and a quoted heredoc, never on the command line.
`fab.py <command> --help` lists every option.

## 1. Check

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout check '2026-12-08-small-dragon'
```

Answer: `{"missing_views": ["back"], "jobs": [...], "one_shot": null, "hand_tools": null,
"gallery_set": [...], "ready": false}`. `ready` is true only when no view is missing, a job is linked, and
both answers are recorded.

The design's Meshy credit spend, shown with the check:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate spend --design '2026-12-08-small-dragon'
```

Answer: `{"design_id", "credits_spent", "by_status", "quotes"}`. Read only; it records nothing.

## 2. Link a job

Roles: `test`, `prototype`, `final`. The job value is an inventory print-job label, never a design id. An
unresolved label, or a missing inventory database, exits 2. Add `--unverified` only if the owner agrees.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" job link --design '2026-12-08-small-dragon' --job '<job-label>' --role 'final'
```

A print not yet in inventory goes to `inventory:log`. Name this sentence for the owner to give it, and write
nothing there yourself: "log a print of small dragon, 38 g of acme-pla-black on the P2S".

## 3. Final photos

From the Photos selection (the owner selects the photos in Photos first). Photos already registered for this
design and kind are skipped.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" photos selection --design '2026-12-08-small-dragon' --kind 'final_photo'
```

Answer: `{"design_id", "written": [{"asset_id", "path", "photos_id"}], "skipped", "failed"}`. Set each view:

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset update '41' --view 'back'
```

From a file (copied into the workspace; the path may be outside it only with `--copy`):

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset add --design '2026-12-08-small-dragon' --kind 'final_photo' --view 'back' --copy --path '/path/to/back.jpg'
```

Views: `front`, `back`, `left`, `right`, `top`, `underside`, `three_quarter`, `detail`, `none`. Required for a final set: front, back and right.

## 4. One-shot and hand tools

Answers are `yes` or `no`; `note` is optional free text.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout record '2026-12-08-small-dragon' --stdin-json <<'FAB_EOF'
{"one_shot": "yes", "hand_tools": "no", "note": "First print was clean; no slicer changes."}
FAB_EOF
```

## 6. Gallery export

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" gallery export '2026-12-08-small-dragon'
```

Answer: `{"imported": 5, "already_exported": 0, "already_in_album": 0, "album": "3D Print Gallery"}`. The set
is the reference and idea photos, the latest approved concept per view, prototype photos, then final photos.
One file is imported per call and each is stamped at once, so after a failure part-way a rerun resumes.

## 7. Close

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" closeout close '2026-12-08-small-dragon'
```

Exit 2 names every missing piece: missing final views, no job linked, no one-shot answer, no hand-tools
answer; a dropped or closed design is refused. Fix what it names, then run it again.

## Errors

- Exit 2, `{"error": ...}`: bad input or a refused close. Fix it or ask.
- Exit 1: a database or file failure, or Photos: osascript failed (error -1743 means the permission was
  denied), or a listing's row count did not match its COUNT header. Report the message and stop. Never retry
  in a loop.
