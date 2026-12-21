# Label models

The `region-labeller` agent reads images, so it runs on a strong model. This build uses a small fixed set.

| `--label-model` | Use |
|---|---|
| `opus` | Default. Read the renders of a figure with small features (eyes, plates, hair). |
| `sonnet` | A cheaper pass for a simple part with two or three large regions. |

The skill sets the model on each dispatch from this table and reports the one it used as `label_model` in the
`paint` answer. It uses any other model only when the owner names it in the session.
