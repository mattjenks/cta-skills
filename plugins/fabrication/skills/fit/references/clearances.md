# Starting clearances for the fit skill

These are starting points, not results. Every value is `assumed`, and a trial replaces this. A value
becomes confirmed only when a stored lesson from a print says so, scoped by printer, nozzle, filament and
orientation. Fit clearances are recorded as lessons and trials as experiments through `fabrication:capture`.
Source for all rows: starting values chosen by the plugin author, not from a manufacturer document and not
from a stored lesson. Treat them as untested defaults.

"Per side" is the gap on one side of the feature, so the diameter changes by twice that.

| Feature | Starting clearance | Status | Notes |
|---|---|---|---|
| Sliding glue fit | 0.2-0.35 mm per side | `assumed` | A trial replaces this. |
| NFC tag pocket | 0.3 mm per side (0.6 mm on the diameter) | `assumed` | Floor 0.4 mm; ceiling at least 0.6 mm on a visible face. A trial replaces this. |
| Snap latch hook | 0.1-0.2 mm added | `assumed` | A trial replaces this. |
| Pinless hinge end clearance | 0.55 mm per side | `assumed` | On trial, not yet printed. A trial replaces this. |
| Magnet pocket | no stored value | none | Start from a stepped coupon; see below. |
| Light socket | no stored value; stepped coupon | none | Start from the stored light's diameter; see below. |

## Magnet pockets

There is no stored clearance for a magnet pocket. Say so, ask for the measured magnet diameter and
thickness, and start from a stepped coupon with the clearance per side stepped around a guess the owner
agrees to. The guess is `assumed`.

## Light sockets

There is no stored clearance for a light socket. Read the light with `light show` and start the coupon from
its diameter, with the default steps from `fabrication:fit` (`--steps` in `references/commands.md`). A
listed diameter is said to be listed, and the owner is asked for a caliper reading. The coupon is required
either way. Every step is `assumed`.

## Reading a row

- Take the start from the row, then step above and below it per side in the coupon.
- Mark each step with its clearance per side so the owner can name the one that fit.
- When a stored lesson matches the printer, nozzle, filament, orientation and hardware, quote it and say
  how it differs from the row here. A lesson for other conditions does not replace the row.
