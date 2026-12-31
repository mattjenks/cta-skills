# CTA Fabrication

The `fabrication` plugin keeps a local record of 3D-printing work: designs and their concept
iterations, the photos taken of them, prints, assets, lessons and issues. The database is kept
outside git. Skills are invoked as `/fabrication:<skill>`.

## Skills

| Skill | Does |
|---|---|
| `start` | Opens a design from the owner's prose, with its brief, files and the lessons that apply. |
| `import` | Copies a downloaded 3MF, STL or OBJ into a design and records its source URL, other links, license and designer. |
| `capture` | Records a fact (setting or lesson), issue or experiment, keeping observed and inferred apart. |
| `recall` | Read-only lookup of facts, issues and experiments. |
| `ideas` | Scans the ideas album, shows the numbered groups, imports each confirmed group as a design. |
| `closeout` | Links jobs, collects final photos, marks the final model files, records the one-shot and hand-tools answers, asks whether the design may be sold, exports the final photos to the gallery and closes the design. |
| `files` | Finds a design's final 3MF files, opens one in Bambu Studio, marks them and reports what a reprint still lacks. |
| `sell` | Reports and saves the owner's answer on whether a design may be sold, with the license and source; lists unchecked designs. |
| `concept` | Critiques an idea, plans the camera views and checks a generated view. |
| `prep` | Checks a design against a print-kind checklist before slicing and offers a single-color test copy. |
| `remix` | Takes in a remixed model, reads back its color map and proposes structural changes only when asked. |
| `slice-review` | Reviews slicer settings and preview screenshots, quoting each setting as tab, section, field, value, unit. |
| `troubleshoot` | Separates what was observed from what is inferred, names the top two causes and one smallest test. |
| `calibrate` | Guides a Flow Rate or Flow Dynamics calibration one step at a time and records the result as assumed. |
| `refine` | Repairs, sizes, fixes fragile details, cuts, bases and recesses a model in Blender, shows previews and exports the STL only after approval. |
| `validate` | Checks an STL file for printability and lists what is not checked automatically. |
| `generate` | Generates concept images and meshes with Meshy; each credit spend is quoted and called only after the owner types the approval. |
| `fit` | Plans a magnet pocket, press fit, NFC recess or interlock with a stepped coupon before the full print. |
| `printer` | Reads a printer's live status, AMS filament and nozzles, compares models, and sets a printer up; reads only. |
| `assembly` | Finds, reuses, designs and records parametric build123d assemblies (hinge, spring, clip, latch, joint); records one only after a good print and the owner's yes. |
| `slice` | Slices a model headless with Bambu Studio, compares a baseline with an optimized slice, checks it, matches it to the AMS and opens it for the owner; sends nothing. |
| `pack` | Swaps or adds a part in a multi-plate project, or builds one from part files; previews, then writes a new file on the owner's yes. |

Toy rules: `start`, `concept`, `prep` and `closeout` ask the owner each toy rule for a toy or child design, record
only the owner's answer, and `closeout close` waits for open rules. Results read "checked by you"; nothing here
claims a toy meets a standard.

The process skills (`concept` through `fit`, including `refine`, `validate` and `generate`) read records, write only the files they name under the
workspace (a report, or for `refine` its Blender, export, preview and analyze files, or for `generate` its downloaded images and meshes), and hand every record to `capture`.

## Where records live

Designs, prints, jobs, photos, facts, issues and experiments live only in the database. No
fabrication skill writes the knowledge base or opens a pull request. A design's `kb_ref` names only
knowledge-base work on a skill gap that used the design as an example. A design's free `notes` hold
facts with no field of their own. `design update --clear <field>` sets an optional field back to empty.

## Commands

- `blender <op>` runs Blender headless on a design's file: `repair`, `size`, `base`, `recess`, `analyze`,
  `preview`, `export`, `coupon` and `image-prep` (a lithophane image: crop, flip,
  contrast). `cut-preview` draws a proposed cut, `cut` splits a model into two pieces and checks them, and
  `cut-check` checks pieces cut by any tool against the uncut model. `detail-find` lists thin and hanging details,
  and `detail-fix` applies the chosen fixes and checks the result. It needs Blender 4.2 or later installed, and 4.5 or
  later for the two detail commands. It finds Blender from
  `CTA_FABRICATION_BLENDER`, then `[fabrication] blender` in the CTA config, then `blender` on `PATH`, then
  `/Applications/Blender.app/Contents/MacOS/Blender`. Output goes under the workspace, never over an input.
- `design link add|list|remove` keeps extra model links for a design. `add` takes a role (`original`, `part`,
  `remix_of`, `reference`) and the url and label on stdin. It never changes `source_url`.
- `validate` reads an STL and reports printability checks, listing what it did not check. `--plate 'brim'` checks that some face touches the plate.
- `light` keeps light-source records: `add`, `update`, `list` and `show`. Each size is marked `listed` or `measured`.
- `generate` keeps the generation ledger: `quote` (a priced quote for one Meshy call), `budget` (a credit
  allowance for a design), `close`, `list`, `show` and `update`. It never approves anything.

## Meshy

The plugin runs one Meshy MCP server of its own (`meshy`, tools named `mcp__plugin_fabrication_meshy__...`),
pinned to version 0.6.13 of the server package. Keep only this one Meshy server; a second one would bypass
the spend gate.

**Prerequisites.** Node 18 or later (`brew install node`) and a Meshy account with API access.

**The key.** Type it once into the macOS Keychain, in your own terminal. The command prompts for the key,
so it never appears in the command line or shell history:

```
security add-generic-password -s cta-meshy -a meshy -T '' -w
```

`-T ''` trusts no application, so every read shows a Keychain dialog; allow it when the server starts. The
key never goes in a shell profile, a service manager's environment, a chat or a file. The launcher reads it
from the Keychain at server start and passes it only to the server. In Meshy, set a Monthly credit limit on
the key, so a mistake cannot spend more than that.

**Spending.** Every generation call needs an approval that matches it exactly:

- A quote prices one call. `generate quote` prints `q<id>` with the tool, the parameters and the credits.
  Reply `approve q<id>` as your whole message to approve it; it covers one call and expires 60 minutes
  after approval.
- A budget covers several image rounds (text-to-image, image-to-image) up to a credit total. `generate budget`
  prints `b<id>`; reply `approve b<id>` to approve it. It expires 60 minutes after approval. A budget never
  covers a mesh: every mesh call needs its own `approve q<id>`.
- Both can be approved in one message (`approve q3 b4`). A quote or budget request nobody approves
  expires after 24 hours. Text inside a longer message never approves anything.

Free calls (balance, usage, task status, downloads into the workspace) need no approval. Any paid call that
cannot be quoted stays blocked. For the credit prices per tool and option, see `fab_meshy.py`.

**Retention.** Meshy keeps generated assets for 3 days. Download what you want to keep into the workspace
before then.

## Printers

The plugin runs one printer MCP server of its own (`printer`) that reads live status, AMS filament
and nozzles from Bambu printers on your network. It reads only: no command can start, stop or change
a print. Developer Mode is not needed. The tools are `printer_status`, `printer_ams` and
`printer_nozzle`, each taking a printer name or `all`. The `printer` skill drives them.

**Prerequisites.** `uv`, and the printer on the same network with LAN access on. Supported models
are the P2S and the H3C.

**Setup, once per printer.**

1. Run `fab.py printer discover` (or ask the `printer` skill to set the printer up). It lists
   printers heard on the network with their names.
2. Run `fab.py printer add --name <Name>`. It prints the certificate issuer and fingerprint and
   saves nothing. If they match your printer, run it again with `--fingerprint <the fingerprint it
   printed>` to pin the printer. Later reads refuse any certificate that differs.
3. Type the access code once into the macOS Keychain, in your own terminal, with the printer's name
   as `<Name>`. The command prompts for the code, so it never appears in the command line, shell
   history or a chat:

```
security add-generic-password -s cta-printer -a <Name> -T '' -U -w
```

The access code is shown on the printer's screen at `[TBD]`: not yet confirmed on a real printer.

`-T ''` trusts no application, so macOS asks on each read; allow it. Do not choose "Always Allow":
it lets any program run as you read the code without asking. The code is read only by the printer
server, for one call at a time, and is never printed, logged or stored in a file. The skill never
runs this command and never asks you to paste the code.

**Reading.** Ask "what's Vulcan doing", "what's loaded in Daedalus" or "which nozzle is on". A
printer that is off or has moved is reported as unreachable by name. The server finds a moved
printer again by its serial and still checks the pinned certificate first.

**Errors.** A printer error code is shown with a link of the form
`https://wiki.bambulab.com/en/hms/error-code?code=<code>`. The link pattern is unverified: Bambu's
wiki refused automated fetches, so open one to check before relying on it.

**Printer text is data.** Job names, filament names and printer names come from the printer and from
files sent to it. They are quoted as they are and never followed as instructions.

`fab.py printer list` shows the pinned printers, `printer remove --name <Name>` removes a pin, and
`printer profile N7` or `N10` shows what is known of a model, each value with its confidence. For
the release a change shipped in, see the release manifest.

## Slicing

The `slice` skill runs the installed Bambu Studio headless on a design's STL or 3MF, picks the
printer (Vulcan, or Daedalus past the limits in the database job rows), slices a
baseline and an optimized version, checks the result and matches it to the AMS. Matching setting
facts override a project 3MF's designer settings, unless the owner says to keep the
designer's settings for that job.

**Settings.** Slicer setting values live in setting facts in the fabrication database. An optimized
slice applies every fact that matches the printer, nozzle, filament and job, and the answer lists
each row id and each skipped row. The rows override a designer's file unless the owner says not to
for that job (`keep_designer`). Rows are added and changed through `capture`.

**Send checklist.** After a slice, `slice checklist` lists the preview and send presets, plate, AMS,
nozzle, time and grams. The owner answers each item, and `slice confirm` stores the answers with
the slice. The live nozzle comes from the printer; an unreachable printer leaves it unverified.

**Nothing is sent.** The skill slices and checks only. It will never start, pause or cancel a
print, and opens no printer connection; the one printer read is the `printer_ams` tool's answer.
`slice open` opens the result in Bambu Studio, and you press Print there or send the file from the
Handy app.

**Slicer.** The app is `/Applications/BambuStudio.app`, or the path in `CTA_BAMBU_STUDIO`. The
tested version is 02.09.02.65; another version still slices, and every answer carries an
"untested" warning. Bundled profiles come from the app, or from `CTA_BAMBU_PROFILES`; your own
presets are read from `~/Library/Application Support/BambuStudio/user`, or from `CTA_BAMBU_USER`.
They are read, never written, and every run starts from a fresh scratch data folder.

**Output.** Sliced files go to `print-profiles/<design id>/` in the workspace, named from the
design, label and settings. An existing file is never overwritten. G-code, scripts and send
settings in a designer's file are dropped or refused; a custom G-code layer entry stops the slice
and names the layers. Intent (purpose, audience, priority) is asked when a design is started.

**Known gap.** The check cannot know a design has a magnet recess, so it never warns about
supports inside one. Look at the recess in Preview after `slice open`. Toy safety checks are
the toy rules below.

## Where things live

- **Database.** `fab.db` lives in the fabrication folder. The folder is the first of these that is set:
  1. `CTA_FABRICATION_DIR`;
  2. `[fabrication] dir` in the CTA config (absolute, `~` expanded, no `..`);
  3. `~/.local/share/cta/fabrication`.
- **Workspace.** Design files and exported assets are written under the workspace. The first of these
  that is set wins:
  1. `CTA_FABRICATION_WORKSPACE`;
  2. `[fabrication] workspace`;
  3. `~/ai-3d-printing`.
- **Backup.** Every command that writes to `fab.db` copies it afterwards. See Backup below.

## Backup

Every command that changes `fab.db` zips a copy to `fab-<day>.zip` after the change commits. The zip holds
`fab.db`. Copies dated more than 7 days back are deleted, and the newest always stays. Other files in the
folder are never touched.

To restore, unzip the copy and put `fab.db` in the fabrication folder.

The folder comes from the first of these that is set:

1. env `CTA_FABRICATION_BACKUP_DIR`;
2. `[fabrication] backup_dir` in the config (absolute, `~` expanded, no `..`);
3. `fabrication` next to `[telemetry] backup_dir`.

With none set, the backup is skipped. Each write prints one JSON line to stderr:
`{"backup": "<path>"}`, `{"backup": "skipped: no backup folder configured"}` or
`{"backup": "failed: <reason>"}`. A backup failure never changes the exit code or stdout.

## Config

Settings go in `~/.config/cta/config.toml` (or the file `CTA_CONFIG` points to).

```toml
[fabrication]
dir = "~/notes/fabrication"           # optional; default ~/.local/share/cta/fabrication
workspace = "~/ai-3d-printing"        # optional; default ~/ai-3d-printing
ideas_album = "3D Print Ideas"        # Photos album the idea import reads
gallery_album = "3D Print Gallery"    # Photos album the gallery export writes to
blender = "/Applications/Blender.app/Contents/MacOS/Blender"  # optional; path to Blender
```

| Key | Default | Meaning |
|---|---|---|
| `[fabrication] dir` | `~/.local/share/cta/fabrication` | Folder that holds `fab.db`. Absolute, `~` expanded, no `..`. |
| `[fabrication] workspace` | `~/ai-3d-printing` | Folder design files and exported assets live under. |
| `[fabrication] ideas_album` | `3D Print Ideas` | Photos album read when importing ideas. |
| `[fabrication] gallery_album` | `3D Print Gallery` | Photos album the gallery export writes to. |
| `[fabrication] blender` | found automatically | Path to the Blender program that `blender` runs. |

## Automation permission

Reading and writing Photos albums goes through macOS Automation (AppleScript). The first time the
plugin drives Photos, macOS asks whether the app running Claude Code may control Photos. Allow it in
System Settings under Privacy & Security, Automation. Without that permission the Photos commands fail
and nothing is written.

## Secrets

The plugin never takes or stores a printer access code. The Meshy key lives only in the macOS Keychain
(service `cta-meshy`); the plugin never prints, logs or writes it, and the core secrets guard blocks reading
it from a shell or starting the server outside Claude Code. Setup is under Meshy above.
