# CTA Fabrication

The `fabrication` plugin keeps a local record of 3D-printing work: designs and their concept
iterations, the photos taken of them, prints, assets, lessons and issues. The database is kept
outside git. Skills are invoked as `/fabrication:<skill>`.

## Skills

| Skill | Does |
|---|---|
| `start` | Opens a design from the owner's prose, with its brief, files and the lessons that apply. |
| `capture` | Records a lesson, issue, experiment or preset, keeping observed and inferred apart. |
| `recall` | Read-only lookup of lessons, presets and issues. |
| `ideas` | Scans the ideas album, shows the numbered groups, imports each confirmed group as a design. |
| `closeout` | Links jobs, collects final photos, records the one-shot and hand-tools answers, exports the gallery set and closes the design. |
| `migrate` | One-time import of knowledge-base facts and projects, in batches that wait for a yes. |
| `concept` | Critiques an idea, plans the camera views and checks a generated view. |
| `prep` | Checks a design against a print-kind checklist before slicing and offers a single-color test copy. |
| `remix` | Takes in a remixed model, reads back its color map and proposes structural changes only when asked. |
| `slice-review` | Reviews slicer settings and preview screenshots, quoting each setting as tab, section, field, value, unit. |
| `troubleshoot` | Separates what was observed from what is inferred, names the top two causes and one smallest test. |
| `calibrate` | Guides a Flow Rate or Flow Dynamics calibration one step at a time and records the result as assumed. |
| `fit` | Plans a magnet pocket, press fit, NFC recess or interlock with a stepped coupon before the full print. |

The process skills (`concept` through `fit`) read records, write at most one report file under the
workspace through `fab.py workspace`, and hand every record to `capture`.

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
- **Backup.** `fab.db` is copied to `<telemetry backup_dir>/../fabrication/fab-<day>.db`. The newest 30
  copies are kept. A missing database is skipped.

## Config

Settings go in `~/.config/cta/config.toml` (or the file `CTA_CONFIG` points to).

```toml
[fabrication]
dir = "~/notes/fabrication"           # optional; default ~/.local/share/cta/fabrication
workspace = "~/ai-3d-printing"        # optional; default ~/ai-3d-printing
ideas_album = "3D Print Ideas"        # Photos album the idea import reads
gallery_album = "3D Print Gallery"    # Photos album the gallery export writes to
```

| Key | Default | Meaning |
|---|---|---|
| `[fabrication] dir` | `~/.local/share/cta/fabrication` | Folder that holds `fab.db`. Absolute, `~` expanded, no `..`. |
| `[fabrication] workspace` | `~/ai-3d-printing` | Folder design files and exported assets live under. |
| `[fabrication] ideas_album` | `3D Print Ideas` | Photos album read when importing ideas. |
| `[fabrication] gallery_album` | `3D Print Gallery` | Photos album the gallery export writes to. |

## Automation permission

Reading and writing Photos albums goes through macOS Automation (AppleScript). The first time the
plugin drives Photos, macOS asks whether the app running Claude Code may control Photos. Allow it in
System Settings under Privacy & Security, Automation. Without that permission the Photos commands fail
and nothing is written.

## Secrets

The plugin never takes or stores a printer access code.
