# Skill list

Every skill, by plugin. Type the command, or say what you want in your own words and Claude picks the skill. To
see skills in order for a goal, start with a [use case](../README.md#use-cases).

## core

Setup, principles and tools for making your own skills and hooks.

| Skill | What it does |
|---|---|
| `/core:init-kb` | Creates a knowledge base as a git repo. |
| `/core:init-principles` | Creates starter principles files. |
| `/core:update-principles` | Adds or changes one rule in your principles. |
| `/core:personalize` | Sets the Plain Direct output style. |
| `/core:config-audit` | Checks whether a repo is safe to open. Run it from outside that repo. |
| `/core:create-skill` | Writes or refactors a skill. |
| `/core:create-hook` | Writes or debugs a hook that enforces a rule. |
| `/core:deliver` | Emails a digest or report to your own address. Other skills call it. |

## plan

| Skill | What it does |
|---|---|
| `/plan:brainstorm` | Talks an idea through, one question at a time. |
| `/plan:prd` | Writes the requirements document for a project. |

## build

| Skill | What it does |
|---|---|
| `/build:loop` | Runs the whole build, from request to pull request. |
| `/build:fix-issue` | Fixes a GitHub issue from root cause to pull request. |
| `/build:prime` | Reads a repo and summarizes it. |
| `/build:design` | Agrees what to build and writes the design. |
| `/build:plan` | Splits an approved design into tasks. |
| `/build:implement` | Builds the approved tasks with tests first, independent ones in parallel. |
| `/build:secure` | Runs the security scanners and fixes findings. |
| `/build:review` | Reviews the whole branch before the PR. |
| `/build:pr` | Opens the code and knowledge-base PRs. |
| `/build:debug` | Finds the root cause of a bug. |
| `/build:validate` | Runs tests, type checks and lint. |
| `/build:commit` | Makes one conventional commit. |
| `/build:review-pr` | Reviews an open PR and posts the review after you confirm. |
| `/build:retro` | Writes up a finished build. |
| `/build:doctor` | Checks for the tools the build skills need. |

## learn

| Skill | What it does |
|---|---|
| `/learn:report` | Writes the weekly report on your skills. |
| `/learn:decide` | Records your decision on a recommendation. |
| `/learn:kb-audit` | Finds facts in your notes that are no longer true. |
| `/learn:kb-fix` | Fixes those facts with you and opens a PR. |
| `/learn:rules-drift` | Finds rules and skill files that no longer match the repo. |
| `/learn:diagnose-session` | Explains why a session was slow, costly or went wrong. |
| `/learn:ablate` | Tests which always-loaded instructions still matter. |

The `/cta-reports` pane lists your reports and lets you decide on each item.

## monitor

| Skill | What it does |
|---|---|
| `/monitor:digest` | Builds and emails the digest. |
| `/monitor:weekly-report` | Runs the weekly checks and emails the report. |
| `/monitor:schedule` | Creates or updates the scheduled tasks. |
| `/monitor:releases` | Reports new releases and adds repos to the watch list. |
| `/monitor:newsletters` | Picks articles and X posts that fit your needs. The digest calls it. |
| `/monitor:tidy` | Moves older digest and report emails to Trash. The scheduled tasks call it. |

## research

| Skill | What it does |
|---|---|
| `/research:search` | Lists and finds saved articles. |
| `/research:update` | Marks articles read, or edits, deletes and restores them. |
| `/research:add` | Stores picked articles. Other skills call it. |

## logistics

| Skill | What it does |
|---|---|
| `/logistics:scan` | Reads shipping emails and records packages. |
| `/logistics:track` | Records a tracking number you give. |
| `/logistics:monitor` | Shows what is on its way and what just arrived. |
| `/logistics:refresh` | Updates status from the carrier pages. |
| `/logistics:receive` | Marks a package received, with its condition. |
| `/logistics:reconcile` | Lists where packages and orders disagree. |
| `/logistics:ship` | Records a parcel you are sending. |
| `/logistics:return` | Records and follows a return. |
| `/logistics:quote` | Looks up published shipping prices. |

## orders

| Skill | What it does |
|---|---|
| `/orders:add` | Saves a print order from one message. |
| `/orders:show` | Answers questions about your orders. |
| `/orders:update` | Changes, splits or undoes an order. |
| `/orders:close` | Closes an order after checking its designs. |

## contacts

| Skill | What it does |
|---|---|
| `/contacts:find` | Finds a person in Google Contacts and reads their details. |
| `/contacts:update` | Adds a contact, a label or a customer number after you allow it. |

## inventory

| Skill | What it does |
|---|---|
| `/inventory:add` | Records orders, products and stock. |
| `/inventory:check` | Answers questions about stock and cost. |
| `/inventory:receive` | Marks ordered items as received. |
| `/inventory:log` | Records prints, used parts and maintenance. |
| `/inventory:update` | Corrects, moves, weighs or undoes a record. |

## fabrication

| Skill | What it does |
|---|---|
| `/fabrication:start` | Opens a design record. |
| `/fabrication:ideas` | Turns photos from your ideas album into designs. |
| `/fabrication:import` | Brings in a downloaded model. |
| `/fabrication:concept` | Checks an idea for printability and plans the views. |
| `/fabrication:generate` | Generates images and models with Meshy. |
| `/fabrication:remix` | Guides changes to a downloaded model. |
| `/fabrication:assembly` | Designs or reuses hinges, clips, latches and joints. |
| `/fabrication:refine` | Repairs, sizes, cuts and exports a model in Blender. |
| `/fabrication:color` | Colors a model for a multicolor print. |
| `/fabrication:fit` | Plans magnet pockets, press fits and interlocks. |
| `/fabrication:validate` | Checks an STL for printability. |
| `/fabrication:prep` | Walks through the pre-print checklist. |
| `/fabrication:slice` | Slices a model and records how the print went. |
| `/fabrication:pack` | Puts parts into a multi-plate project. |
| `/fabrication:slice-review` | Reviews a slice from a screenshot or numbers. |
| `/fabrication:printer` | Reads printer status, loaded filament and nozzles. |
| `/fabrication:calibrate` | Guides a flow calibration. |
| `/fabrication:troubleshoot` | Diagnoses a print defect or connection fault. |
| `/fabrication:capture` | Saves a setting, lesson or issue. |
| `/fabrication:recall` | Looks up what past prints taught you. |
| `/fabrication:closeout` | Collects final photos and closes a design. |
| `/fabrication:files` | Finds, checks and opens a design's final model files. |
| `/fabrication:sell` | Records and reports whether you may sell a design. |
