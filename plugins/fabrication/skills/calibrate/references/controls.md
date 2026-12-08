# The four controls and how to keep them apart

Names, values and source links only. Bambu Studio is the slicer. Sources were read on 2026-12-08 through
search results of the manufacturer's wiki; the full pages could not be opened (HTTP 402), so every cell not
confirmed there says "path not confirmed". Every name marked "(per search summary)" is as named in a search
result: check it in the app before stating it as a path. Every value is `assumed` until a print confirms it.
The four-controls table and the "Leaves alone" column are this skill's own definitions, with no wiki source.

## Sources (checked 2026-12-08)

| Short name | Page |
| --- | --- |
| flow-dynamics | https://wiki.bambulab.com/en/software/bambu-studio/calibration_pa |
| flow-rate | https://wiki.bambulab.com/en/software/bambu-studio/calibration_flow_rate |
| flow-rate-auto | https://wiki.bambulab.com/en/knowledge-sharing/flowrate-calibration-by-microlidar |
| third-party | https://wiki.bambulab.com/en/bambu-studio/Calibration |
| under-extrusion | https://wiki.bambulab.com/en/filament-acc/filament/print-quality/under-extrusion |

## The four controls

PA (pressure advance) is how the printer compensates for the lag in extrusion when the toolhead speeds up or
slows down. Bambu Studio's name for its calibration is Flow Dynamics. Flow Rate is a different calibration.

| Control | What it is | What it changes | Keep it apart with |
| --- | --- | --- | --- |
| Filament preset and flow ratio | The filament preset and its Flow Ratio value, a multiplier on extruded plastic | How much plastic every line gets | The flow ratio belongs to the preset, not to a slot or to a PA value |
| AMS slot material | The type and color the printer is told a slot holds | Which temperatures and settings the printer assumes for that slot | It names what is loaded; it does not tune extrusion |
| PA profile | The K value (PA value) stored for a filament | How extrusion is timed against toolhead acceleration and deceleration | It is a timing value, never a flow multiplier |
| AMS mapping | Which sliced filament goes to which AMS slot when sending a print | Which slot feeds which part of the model | It is chosen when sending; it does not change any value |

## Calibrations and the control each changes

| Calibration | Changes | Leaves alone | Modes (per search summary) | Source |
| --- | --- | --- | --- | --- |
| Flow Rate | Filament preset and flow ratio | AMS slot material, PA profile, AMS mapping | Auto and Manual; Manual has coarse (80 to 120 percent, 5 percent steps) and fine (91 to 100 percent, 1 percent steps) | flow-rate, flow-rate-auto |
| Flow Dynamics | PA profile | Filament preset and flow ratio, AMS slot material, AMS mapping | Auto-Calibration and Manual Calibration; P1 supports manual only | flow-dynamics |

Order: Flow Dynamics before Flow Rate (per search summary). Recalibrate after a new filament brand or model, a
nozzle change, or a change of max volumetric speed or print temperature (per search summary).

## Bambu Studio names

| Name | Tab | Section | Field or option | Value | Source |
| --- | --- | --- | --- | --- | --- |
| Flow Dynamics | Calibration (per search summary) | path not confirmed | Auto-Calibration, Manual Calibration (per search summary) | K value (PA value) | flow-dynamics |
| Flow Rate | Calibration (per search summary) | path not confirmed | Auto, Manual (per search summary) | Flow Ratio, rare above 1.00 | flow-rate, under-extrusion |
| Flow Ratio | path not confirmed | Filament settings page (per search summary) | Flow ratio | multiplier, 1.00 typical | under-extrusion |
| Filament type and color for manual calibration | Device (per search summary) | path not confirmed | path not confirmed | the filament in use | flow-dynamics |
| Sync of filament list from AMS | path not confirmed | path not confirmed | path not confirmed | none | flow-rate |
| Flow Dynamics mode per print (Open, Off) | path not confirmed | path not confirmed | path not confirmed | Open or Off, on H2D, H2S, P2S and X2D (per search summary) | flow-dynamics |
| AMS mapping when sending | path not confirmed | path not confirmed | path not confirmed | slot per filament | path not confirmed |
| K value above which to clean first | path not confirmed | path not confirmed | path not confirmed | 0.04 to 0.05 (per search summary) | flow-dynamics |
