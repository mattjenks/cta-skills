# Changelog

## [1.1.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.0.1...logistics-v1.1.0) (2026-12-03)


### Features

* **logistics:** monitor shows every direction by default ([44d2d71](https://github.com/mattjenks/cta-skills/commit/44d2d712caefb762023f54ed7c04a49a55287109))
* **logistics:** monitor shows every direction by default ([48c9ad7](https://github.com/mattjenks/cta-skills/commit/48c9ad7c6042c179475f9fba63dedc9150c1ee7e))

## [1.0.1](https://github.com/mattjenks/cta-skills/compare/logistics-v1.0.0...logistics-v1.0.1) (2026-12-02)


### Bug Fixes

* **logistics:** close the Chrome tabs scan and monitor open ([1b3a67e](https://github.com/mattjenks/cta-skills/commit/1b3a67e1bef4b35a5f26865488bec0e539285236))
* **logistics:** open the refresh tab once, before the first row ([b8d5c77](https://github.com/mattjenks/cta-skills/commit/b8d5c778542f6049164b358022b2f195daea0546))
* **logistics:** tighten tab cleanup wording, tests and evals ([35dd655](https://github.com/mattjenks/cta-skills/commit/35dd65553218e9ce92f6fe0ec96c98d92c573413))

## [1.0.0](https://github.com/mattjenks/cta-skills/compare/logistics-v0.2.0...logistics-v1.0.0) (2026-12-02)


### ⚠ BREAKING CHANGES

* **logistics:** scan drops its schedule; scan and refresh return collector JSON

### Features

* **logistics:** collector JSON from mail summary and monitor ([3468968](https://github.com/mattjenks/cta-skills/commit/3468968e04e73b3dbe682bbd3180e160df362ea7))
* **logistics:** scan drops its schedule; scan and refresh return collector JSON ([15267f9](https://github.com/mattjenks/cta-skills/commit/15267f9ceadf71ba5d6097da85d0a2cb4cae5ed7))


### Bug Fixes

* **logistics:** board refresh state reads the write time ([fd74216](https://github.com/mattjenks/cta-skills/commit/fd74216344258df24992e02976317b5b25d222e2))

## [0.2.0](https://github.com/mattjenks/cta-skills/compare/logistics-v0.1.0...logistics-v0.2.0) (2026-12-01)


### Features

* **logistics:** carrier detection and tracking links from tracking_number_data ([e32d815](https://github.com/mattjenks/cta-skills/commit/e32d8151df27ed78560108ec263378e565c99980))
* **logistics:** household and mailbox config ([a1c808e](https://github.com/mattjenks/cta-skills/commit/a1c808eec21f83166d1e39458a7efba04077c439))
* **logistics:** logi CLI for tracking numbers, events and shipments ([329a004](https://github.com/mattjenks/cta-skills/commit/329a0049275222d3c013376aa55c2ae583918265))
* **logistics:** monitor lists en route then recent arrivals ([302a785](https://github.com/mattjenks/cta-skills/commit/302a785495f8815c4023803ec254356fc71fd401))
* **logistics:** plugin scaffold and shipment database ([36b0e31](https://github.com/mattjenks/cta-skills/commit/36b0e3145ed305c7127805100046f35e6a1443d6))
* **logistics:** shipment tracking plugin with email scan and status board ([5d8c488](https://github.com/mattjenks/cta-skills/commit/5d8c48862ec9fbaca7018e1e2947ad8c877fcece))
* **logistics:** task 6 mail bookkeeping; delegated mailboxes are never changed ([4788194](https://github.com/mattjenks/cta-skills/commit/4788194cfb70a8c0924b297b53a7d43796027ac6))
* **logistics:** task 7 receive, ship, return, quote and reconcile ([df12feb](https://github.com/mattjenks/cta-skills/commit/df12febbb1cf2c2891564bc8a167f4f5a3e9e1d7))
* **logistics:** task 8 track, scan, monitor, receive, ship, return, reconcile and quote skills ([7092abb](https://github.com/mattjenks/cta-skills/commit/7092abbf233b11844b003c44538860c68de14833))


### Bug Fixes

* **logistics:** bound detect's token-run span so long lines stay fast ([1ad163c](https://github.com/mattjenks/cta-skills/commit/1ad163cb8161a4cb96a4c2625f920738dab8368b))
* **logistics:** browser mailboxes are read-only without delegated flag ([ea3dc2f](https://github.com/mattjenks/cta-skills/commit/ea3dc2f3c8362b8209ec30c9fd1c55aa1c8e877c))
* **logistics:** eta rank across event order and future --at check ([998a30e](https://github.com/mattjenks/cta-skills/commit/998a30e0e124b90c08aa9c449c24ba2f154bd5d8))
* **logistics:** quote add always stores estimates; drop --no-estimate ([81ca57d](https://github.com/mattjenks/cta-skills/commit/81ca57d3a0f9444a7895cf3c06c9ebae24d66c94))
* **logistics:** scan stops tidying a mailbox after a failed mail action ([5837663](https://github.com/mattjenks/cta-skills/commit/58376630f9a864d6a68da1117817577f861e2248))
* **logistics:** scheduled scan invokes /logistics:scan; monitor and quote wording ([a098b69](https://github.com/mattjenks/cta-skills/commit/a098b692af121afde15d56c8798fef6300fabcf7))

## 0.1.0 — logistics

- Plugin scaffold and the shipment database: shipments, events, mail seen and quotes, with undo.
