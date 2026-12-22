# Label models

The labeller agents read images, so they run on a strong model. The default depends on the route.

| `--label-model` | Outlines (`feature-labeller`) | Numbered regions (`region-labeller`) |
|---|---|---|
| `sonnet` | Default. | A cheaper pass for a simple part with two or three large regions. |
| `opus` | The other option. | Default. Figures with small features (eyes, plates, hair). |

`sonnet` is the default for outlines because of two test models. On them it met the target for a feature that
wraps around the model, and `opus` missed it.

The skill sets the model on each dispatch from this table and reports the one it used as `label_model`. It
uses any other model only when the owner names it in the session.
