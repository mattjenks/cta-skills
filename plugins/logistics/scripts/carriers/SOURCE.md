# Source of the vendored carrier data

- Repo: https://github.com/jkeen/tracking_number_data (MIT, see `LICENSE-tracking_number_data`)
- Commit: `03af203a4eb34981fa79b9670b20ab7945a96f2d`
- Commit date: 2026-09-02
- Files: `couriers/{ups,fedex,usps,dhl,ontrac,amazon}.json`, copied unchanged under the same names
  (every courier file the plan names exists upstream under that name; no mapping needed).

## Tracking links (checked 2026-12-01 with `curl -sL` and a browser User-Agent, number substituted)

| Carrier | Link form | Result |
| --- | --- | --- |
| usps | `https://tools.usps.com/go/TrackConfirmAction?tLabels={n}` | 401/403 to scripted requests (bot protection); host answers 302 at its root. Form kept. |
| ups | `https://www.ups.com/track?tracknum={n}` | 200 |
| fedex | `https://www.fedex.com/fedextrack/?trknbr={n}` | 200, redirects to `/wtrk/track/?trknbr={n}` |
| dhl | `https://www.dhl.com/us-en/home/tracking.html?tracking-id={n}` | HTTP/2 stream error to scripted requests (bot protection); host answers 302 at its root. Form kept. |
| ontrac | `https://www.ontrac.com/tracking/?number={n}` | 200 |
| amazon | `https://track.amazon.com/tracking/{n}` | 200 |

`{n}` is the normalized number, percent-quoted with `safe=""`.

## Validation

A number is accepted on its regex plus check digit (`mod10`, `mod7`, `s10`, `luhn`, `mod_37_36`,
`sum_product_with_weightings_and_modulo`). The files' `additional` lookup tables are not used.
