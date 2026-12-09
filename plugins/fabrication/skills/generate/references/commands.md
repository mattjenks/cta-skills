# Commands the generate skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" ...`. Every argument value is in single
quotes. Free text (a prompt) goes in the JSON on stdin with `--stdin-json` and a quoted heredoc, never on the
command line. `fab.py generate --help` lists every option. There is no approve command: only the owner's typed
`approve q<id>` or `approve b<id>` approves.

## Recall first

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" recall --printer 'P2S' --nozzle '0.4' --filament '<slug>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" design show '<id>'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" asset list --design '<id>' --kind 'concept'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate list --design '<id>'
```

## Quote

The JSON holds exactly `{"params": {...}}`, the call's parameters. A budgeted image round adds `--budget`.

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate quote --design '<id>' --tool 'meshy_image_to_image' --stdin-json <<'FAB_EOF'
{"params": {"ai_model": "nano-banana-2", "prompt": "<one change>; camera, pose, proportions, colors, lighting and framing stay fixed", "input_task_id": "<previous task id>"}}
FAB_EOF
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate quote --design '<id>' --tool 'meshy_image_to_image' --budget 'b3' --stdin-json <<'FAB_EOF'
{"params": {"ai_model": "nano-banana-2", "prompt": "<one change>", "input_task_id": "<previous task id>"}}
FAB_EOF
```

Answer: `quote` (`q<id>`), `credits`, `status` (`quoted`, or `approved` inside a budget), `tool`, `params`,
`canonical`, `budget_left`. Make the call with `params` exactly as printed.

## Budget

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate budget --design '<id>' --credits '60'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate close 'b3'
```

Answer: `budget` (`b<id>`), `credits`, `status`. Credits are a whole number from 1 to 1000.

## After a call

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate show 'q12'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate update 'q12' --status 'succeeded'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate update 'q12' --status 'failed'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate update 'q12' --asset-id '41'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" generate spend --design '<id>'
```

`show` gives `task_id` once the call was made. `update` can only finish a spent quote or record an asset of the
same design; it never approves anything. `spend` gives `credits_spent` and `by_status`.

## Where a download goes

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'concept' --stem 'round' --ext 'png'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'mesh' --stem 'mesh' --ext 'glb'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/fab.py" workspace --design '<id>' --kind 'reference' --stem 'photo' --ext 'jpg'
```

`path` is the absolute new file name: use it as `save_to`. `folder` plus a registered file's name is that
file's absolute path for `reference_file_paths` or `file_path`. The `reference` call is only for finding the
folder.

## Meshy tool parameters

The gate blocks a spend whose parameters differ from the approved quote, and a download whose `save_to` is not
a new file in the design's `concepts` or `generated-meshes` folder. Parameter names from the server:

| Tool | Parameters used |
|---|---|
| `meshy_text_to_image` | `ai_model`, `prompt`, `generate_multi_view`, `aspect_ratio`, `pose_mode`, `remove_background` |
| `meshy_image_to_image` | `ai_model`, `prompt`, one source: `input_task_id`, `reference_file_paths` (1 to 5 absolute paths) or reference URLs; `generate_multi_view`, `aspect_ratio` |
| `meshy_image_to_3d` | `input_task_id` (one image) or `file_path` (absolute); `ai_model` (default `latest`), `should_texture`, `texture_resolution`, `geometry_resolution`, `target_polycount` |
| `meshy_multi_image_to_3d` | `input_task_id` (a view set) or `file_paths` (1 to 4 absolute); same options |
| `meshy_text_to_3d` | `prompt`, `ai_model`, `geometry_resolution`, `target_polycount` |
| `meshy_download_model` | `task_id`, `format` (`glb`, or `stl` when asked), `save_to` |

Image `ai_model` values: `nano-banana`, `nano-banana-2`, `nano-banana-2-lite`, `nano-banana-2-1`,
`nano-banana-pro`, `gpt-image-2`, `gpt-image-2-5-flare`, `gpt-image-2-5-sunburst`. `meshy-7` is refused for
generation. A parameter or model the quote cannot price exits 2.

## Reading the answer

Exit 2 is a refused value: an unknown parameter, an unpriced model, a path outside the workspace or not
registered, an `input_task_id` that is not a succeeded task of this design, or a quote over the budget. Exit 1
is a database failure. The gate's block messages come back on the Meshy call itself: say them as written.
