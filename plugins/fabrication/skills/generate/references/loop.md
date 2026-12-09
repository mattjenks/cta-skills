# The image loop

Rounds of concept images, then one mesh. Each step is a quote the owner approves, except image rounds inside
an approved budget.

## 1. Start

- A starting photo of the owner's: register it through `fabrication:capture` as kind `reference` before
  anything else. Meshy takes 1 to 5 references as `reference_file_paths`, JPG, PNG or WebP, at most 20 MB each.
  Give exactly one source per call: `input_task_id`, `reference_file_paths` or reference URLs.
- A new image from words only: `meshy_text_to_image`. From a photo or an earlier round:
  `meshy_image_to_image`.
- A view set (front, side, back in one task): `generate_multi_view` true. It does not combine with
  `aspect_ratio`.

## 2. Budget, once

Ask what the owner will spend on image rounds, then `generate budget`. It prints `b<id>`. Tell the owner to
type `approve b<id>` as the whole message, and stop. A budget lasts 60 minutes from approval and covers image
rounds for that design only. Then for each round, `generate quote --budget 'b<id>'`: it is approved at once and
its expected credits come off the budget. A quote that would go over is refused with exit 2; ask for a bigger
budget or stop. `generate close 'b<id>'` ends a budget early.

## 3. Each round

1. Quote against the budget; show one line (tool, model, option, credits, `budget_left`).
2. Call the image tool with exactly the quoted parameters.
3. Poll no faster than every 10 s, download with `save_to` from `workspace`, hand the files to
   `fabrication:capture`, record the asset id with `generate update`.
4. Show the image. `fabrication:concept` checks the landmarks.
5. Report credits left: the budget's, then the account's from `meshy_check_balance`.
6. The owner names the one change. The next round is `meshy_image_to_image` with `input_task_id` set to the
   previous round's task id (`generate show`) and a prompt that changes that one thing and says everything
   else stays fixed. A source task must be inside Meshy's 3-day retention; past that, register the downloaded
   image as a `reference` and use `reference_file_paths`.

A changed prompt, model or any other parameter is a new quote. A budget lasts 60 minutes from approval; after
that ask for a new `b<id>`.

## 4. The mesh

When the owner approves the view set, quote the mesh on its own; it never draws on a budget.

- One image: `meshy_image_to_3d` with `input_task_id` (a task with exactly one image), or `file_path` for a
  registered local photo.
- A view set: `meshy_multi_image_to_3d` with `input_task_id` set to the view-set task, or `file_paths`.
- Words only: `meshy_text_to_3d`.

Ask whether the mesh needs a texture. Texturing costs more; say the quote's figure. Leave `ai_model` out and
the quote fills in `latest`; use the `params` the quote prints. Show the quote and the balance after, give the
owner `approve q<id>`, and stop.

Then call, poll, download to the `mesh` folder as `.glb` (an STL only if the owner asks, as a separate
`save_to` with an `.stl` name), hand to `fabrication:capture`, and send the `.glb` to `fabrication:refine`
for repair first.
