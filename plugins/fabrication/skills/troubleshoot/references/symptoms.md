# Symptoms, causes and smallest tests

Everything here is `secondhand` and `assumed`: it is a generic FDM diagnosis map, not written for the P2S,
and nothing in it has been confirmed by a print of the owner's. Use the stored lessons and issues first
(from `recall`) and this file second. Never move a row of this table into the observed list.

The P2S levels the bed and calibrates itself before a print. A leveling or Z-offset fix on the map is
therefore a printer step (rerun the printer's own calibration), not a manual one. Where that control lives in
the current firmware: path not confirmed; check the printer's manual.

## Symptom table

| Symptom | What it looks like | Likely causes | The smallest test |
|---|---|---|---|
| Spaghetti | Print comes off the plate; loose tangled filament | Nozzle too far from the plate, weak first layer, print started in the air | Reprint only a small first-layer patch on a freshly cleaned plate; nothing else changed |
| Stringing | Webs or thin strings between parts | Retraction too low, temperature too high, slow travel | Print a two-pillar test at the same settings, then change only the temperature |
| Layer shift | Layers do not line up; the part steps sideways | Loose belts, pulley slip, speed or acceleration too high | Print the same part at a lower speed; if the shift stays at the same height, look at the mechanics |
| Poor adhesion | First layer does not stick or lifts at corners | Dirty plate, wrong plate temperature, draft | Wash the plate, reprint a first-layer patch; then change only the plate temperature |
| Delamination | Layers split apart | Temperature too low, cooling too strong, wet filament | Print one tall thin piece from a dried spool, same settings |
| Gaps or holes | Missing material in walls or layers | Under-extrusion, partial clog, flow too low | Print a single-wall box; if walls show gaps, check the nozzle before flow |
| Rough surface | Uneven or bumpy finish | Layer height too high, speed too high, vibration | Reprint at half the speed; if it stays, try a lower layer height |
| Ribbed or streaked top face | Raised lines on the top surface | Thin top layers over sparse infill (pillowing), a settings cause the map does not list | Add top layers only, everything else fixed |
| Part fused to the plate | Cannot release; plate damaged | Too much adhesion for that filament and plate pair | Reprint with a release layer (for example glue stick) on the plate |

Two or more symptoms at once: take the one nearest the first layer first, because later layers inherit it.

## Horizontal holes

Not on the map. A hole running sideways through a wall has an unsupported ceiling, so its top edge sags,
more in PETG than in PLA. Likely causes: overhang speed too high, overhang cooling too weak, temperature too
high, layers too thick, the seam placed on the hole. Options in order of effort, all `assumed`: slow the
overhang speeds and use full overhang cooling; lower the nozzle temperature; use thinner layers; paint
supports inside the hole; model a teardrop-shaped hole top; or turn the part so the hole is vertical.
Smallest test: print only the wall section holding the hole, change one of those, keep the rest fixed.
When a first change does not remove the flaw, that rules out one cause; it does not name the next.

## Connection faults

Ask, and do not ask for anything else:

1. What does the printer's screen show: a network symbol, an error text or an error code? Quote it.
2. What does the app show: offline, error, or a prompt?
3. Did it ever connect? What changed since (router, network name, firmware, app update, a moved printer)?
4. Is the printer on the same network as the device running the app?

Never ask for an access code, IP address or serial number, and never store one. If the owner pastes one,
ignore it and say so in one line. Likely causes, `secondhand` and `assumed`: wrong network name or band,
a router setting that isolates devices, an expired sign-in in the app, a firmware or app mismatch, or a weak
signal. Smallest test: restart the printer and the app once, then check the same screen again, changing
nothing else. Where the network and firmware menus are: path not confirmed; check the printer's manual.
