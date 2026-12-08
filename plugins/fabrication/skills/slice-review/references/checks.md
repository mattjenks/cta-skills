# Slice checks and the settings that change them

Names, values and source links only. Bambu Studio is the slicer. Preview is its view of the sliced result.
Sources were read on 2026-12-08 through search results of the manufacturer's wiki; the full pages could not
be opened, so every cell not confirmed there says "path not confirmed". Every value is `assumed` until a
print confirms it.

## Sources (checked 2026-12-08)

| Short name | Page |
| --- | --- |
| support | https://wiki.bambulab.com/en/software/bambu-studio/support |
| support-painting | https://wiki.bambulab.com/en/software/bambu-studio/support-painting |
| overhang | https://wiki.bambulab.com/en/filament-acc/filament/print-quality/overhang |
| slow-overhang | https://wiki.bambulab.com/en/software/bambu-studio/slow-down-for-overhang |
| cooling | https://wiki.bambulab.com/en/software/bambu-studio/auto-cooling |
| layer-height | https://wiki.bambulab.com/en/software/bambu-studio/layer-height |
| first-layer | https://wiki.bambulab.com/en/knowledge-sharing/identify-and-fix-first-layer-issues-with-a-test-print |
| spaghetti | https://wiki.bambulab.com/en/filament-acc/filament/print-quality/spaghetti |
| prime-tower | https://wiki.bambulab.com/en/software/bambu-studio/parameter/prime-tower |
| flush | https://wiki.bambulab.com/en/software/bambu-studio/reduce-wasting-during-filament-change |
| release-2.9.2 | https://wiki.bambulab.com/en/software/bambu-studio/release/release-note-2-9-2 |

When is one of `before slicing`, `checked in Preview`, `chosen when sending`. `chosen when sending` means
set in the send or print dialog, not in the slice.

## First layer

Look at: the first layer in Preview (even coverage, no gaps, no lines lifting at corners).

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| First layer height | Process | Quality | Layer height (first layer field) | nozzle diameter x 50% (0.2 for a 0.4 nozzle) | mm | before slicing | layer-height |
| Initial layer speed | path not confirmed | path not confirmed | path not confirmed | 30 or less | mm/s | before slicing | spaghetti |
| Initial layer infill speed | path not confirmed | path not confirmed | path not confirmed | 60 or less | mm/s | before slicing | spaghetti |
| Plate type | path not confirmed | path not confirmed | path not confirmed | the plate in use | none | chosen when sending | path not confirmed |
| First layer seen in Preview | Preview | path not confirmed | path not confirmed | assumed ok if even | none | checked in Preview | first-layer |

## Supports

Look at: where support appears under overhangs and floating parts, and whether it can be reached to remove.

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Enable support | path not confirmed | path not confirmed | Enable support (name per support page) | on or off | none | before slicing | support |
| Support style | path not confirmed | path not confirmed | Tree Slim, Tree Strong (style names per support page) | Tree Slim merges branches for less volume | none | before slicing | support |
| Threshold angle | path not confirmed | path not confirmed | Threshold angle | 30; larger gives more support | degrees | before slicing | support |
| Support painting | path not confirmed | path not confirmed | path not confirmed | per region | none | before slicing | support-painting |
| Support seen in Preview | Preview | path not confirmed | path not confirmed | none | none | checked in Preview | support |

## Overhangs

Look at: rough, drooping or curling surfaces on steep or bridged areas in Preview.

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Overhang angle (a property of the model) | none | none | none | under 45 suggests support per the page | degrees | checked in Preview | overhang |
| Overhang slowing | path not confirmed | path not confirmed | Slow down for overhangs (name per page) | 10 to 60 for overhang speeds | mm/s | before slicing | overhang, slow-overhang |
| Overhang threshold (cooling) | path not confirmed | path not confirmed | path not confirmed | 0 forces cooling of all outer walls | percent of unsupported line width | before slicing | cooling |

An overhang angle (slope against the bed) and an overhang threshold (share of unsupported line width) are
different things; say which one is meant.

## Time

Look at: the estimated total time in Preview, and what drives it (color changes, layer height, supports).

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Layer height | Process | Quality | Layer height | reasonable range 20% to 70% of nozzle diameter | mm | before slicing | layer-height |
| Estimated time | Preview | path not confirmed | path not confirmed | read, not set | hours and minutes | checked in Preview | none |

## Grams

Look at: total filament weight, and the share used by supports and purge.

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Estimated weight | Preview | path not confirmed | path not confirmed | read, not set | g | checked in Preview | none |
| Support style | path not confirmed | path not confirmed | Tree Slim | less support volume | none | before slicing | support |
| Prime volume | Filament settings | path not confirmed | Prime volume | per filament | mm3 | before slicing | prime-tower |

## Purge

Look at: prime tower size and position, filament changes count, flush grams (multicolor only).

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Prime tower width | path not confirmed | path not confirmed | width (name per page); conflicts with the Rib Wall option | per page | mm | before slicing | prime-tower |
| Prime volume | Filament settings | path not confirmed | Prime volume | per filament | mm3 | before slicing | prime-tower |
| Flushing volumes multiplier | path not confirmed | Flushing volumes table | Multiplier | 1.00 (0.90 gives 10% less) | ratio | before slicing | flush |
| Flushing volumes, from and to pairs | path not confirmed | Flushing volumes table | each from and to cell | automatic from color and material | mm3 | before slicing | flush |
| Manual flush volume limit | path not confirmed | path not confirmed | path not confirmed | up to 2000 in release 2.9.2; printer firmware may limit | mm3 | before slicing | release-2.9.2 |

## Magnet recess

Look at: the recess in Preview (open at the right layer, depth and position as designed, a pause or filament
change placed so the magnet can be inserted).

| Setting | Tab | Section | Field | Default or value | Unit | When set | Source |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Recess depth and size | none, a property of the model | none | none | as designed | mm | before slicing | none |
| Pause at a layer to insert the magnet | path not confirmed | path not confirmed | path not confirmed | assumed needed | layer number | before slicing | path not confirmed |
| Recess seen in Preview | Preview | path not confirmed | path not confirmed | open and clear | none | checked in Preview | none |
