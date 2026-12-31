# Changelog

## [1.7.2](https://github.com/mattjenks/cta-skills/compare/logistics-v1.7.1...logistics-v1.7.2) (2026-12-31)


### Bug Fixes

* **logistics:** drop received packages from the board ([5171d4c](https://github.com/mattjenks/cta-skills/commit/5171d4caff2af3d5c35ff767dddc59b26afef806))
* **logistics:** drop received packages from the board ([6d91d03](https://github.com/mattjenks/cta-skills/commit/6d91d03acfd78de2be6559c9cac6b6eae0df04b4))

## [1.7.1](https://github.com/mattjenks/cta-skills/compare/logistics-v1.7.0...logistics-v1.7.1) (2026-12-21)


### Bug Fixes

* **logistics:** make the Informed Delivery sync a numbered scan step and report it ([58fbc41](https://github.com/mattjenks/cta-skills/commit/58fbc41638af44e3fe68a111fcbc8df418f4168c))
* **logistics:** make the Informed Delivery sync a numbered scan step and report it ([cdc5829](https://github.com/mattjenks/cta-skills/commit/cdc58290a3fcff87649fbb74306c9c11295a8c06))

## [1.7.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.6.1...logistics-v1.7.0) (2026-12-20)


### Features

* **monitor:** newsletter insights in the morning digest; logistics archive marks read ([d34d460](https://github.com/mattjenks/cta-skills/commit/d34d460bfc60aa94d206308490e74c77c12deb0a))


### Bug Fixes

* **logistics:** mark archived mail read and file it under cta/logistics/captured ([5167b7c](https://github.com/mattjenks/cta-skills/commit/5167b7c618f1fd3d27d592630dcef7e299a684ac))

## [1.6.1](https://github.com/mattjenks/cta-skills/compare/logistics-v1.6.0...logistics-v1.6.1) (2026-12-20)


### Bug Fixes

* **inventory:** record filament order lines as filament products ([f9a9c38](https://github.com/mattjenks/cta-skills/commit/f9a9c38afc36eb61e5757ffc1fecea9de65df181))
* **inventory:** record filament order lines as filament products ([ae53015](https://github.com/mattjenks/cta-skills/commit/ae53015462a7da5685992a7f6038a36e6aec4e7d))

## [1.6.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.5.1...logistics-v1.6.0) (2026-12-20)


### Features

* **logistics:** sync the USPS Informed Delivery digest ([8bcb4f2](https://github.com/mattjenks/cta-skills/commit/8bcb4f2714ea6a51bf154418d8b69881fde1b0ba))
* **logistics:** sync the USPS Informed Delivery digest into tracking ([949bf9d](https://github.com/mattjenks/cta-skills/commit/949bf9d6e8c58030704fd34a8de2ef76e538ce33))


### Bug Fixes

* **logistics:** keep the scan skill within its 150-line budget ([3e98efe](https://github.com/mattjenks/cta-skills/commit/3e98efe29abc911c66db804df344de94a640bc03))

## [1.5.1](https://github.com/mattjenks/cta-skills/compare/logistics-v1.5.0...logistics-v1.5.1) (2026-12-11)


### Bug Fixes

* **logistics:** refresh waits for carrier pages and retries blocked rows in Chrome ([29bf6c7](https://github.com/mattjenks/cta-skills/commit/29bf6c7fb626a490cca1e20f45ed50a31a2cc2cf))
* stale package rows in the daily digest (refresh waits, Chrome retry, blocked rows surfaced) ([548ab50](https://github.com/mattjenks/cta-skills/commit/548ab501ccdbaf54e5fbd28befbe98fac033f77e))

## [1.5.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.4.0...logistics-v1.5.0) (2026-12-04)


### Features

* **logistics,monitor:** unattended carrier-page refresh and parcel destinations ([aa2193e](https://github.com/mattjenks/cta-skills/commit/aa2193ee5d618a11627540aae3abdd238e5d9800))
* **logistics:** destination city and state on shipments ([b9bdd9e](https://github.com/mattjenks/cta-skills/commit/b9bdd9eba4bf63ea9117764dd32c7ce8003ea581))
* **logistics:** record where an outbound parcel is going ([0a1767b](https://github.com/mattjenks/cta-skills/commit/0a1767bc8a92ab6bc78596904168b10a9509a6f9))
* **logistics:** refresh report for the digest ([dda9e35](https://github.com/mattjenks/cta-skills/commit/dda9e35780b6f4a3426ae816844f54e7b672e49b))
* **logistics:** refresh skill reads carrier pages ([a2bd13c](https://github.com/mattjenks/cta-skills/commit/a2bd13c82b57c040cf790a83072b5694422960e5))
* **logistics:** ship and track record the destination ([b7d657f](https://github.com/mattjenks/cta-skills/commit/b7d657f23378de4630c08b5167c04e8dd3d846b2))


### Bug Fixes

* **logistics:** carrier-page detail rejects digits like location ([87a2056](https://github.com/mattjenks/cta-skills/commit/87a205630b0c6479bfe82c942fe998e593c513a8))
* **logistics:** refresh collector section closes tabs before the report ([9e54917](https://github.com/mattjenks/cta-skills/commit/9e549179231a192a3c671c5a4bc06bac572372b3))
* **logistics:** refresh report takes the monitor filters so unread rows are not counted ([562618d](https://github.com/mattjenks/cta-skills/commit/562618dd790253345a1b4dc6d3940e71fa927329))
* **logistics:** refresh says browser none when Chrome also refuses ([af211e0](https://github.com/mattjenks/cta-skills/commit/af211e0fb961af15d2918ab1b9c05e899037109d))
* **logistics:** reject any digit in a carrier page location ([0ba3297](https://github.com/mattjenks/cta-skills/commit/0ba32971570f5b3c21ffb1f64be55cacf3e4e17d))

## [1.4.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.3.0...logistics-v1.4.0) (2026-12-04)


### Features

* **logistics:** mail release re-opens no_tracking mail for one re-read ([8e8dc98](https://github.com/mattjenks/cta-skills/commit/8e8dc9878b41a1fd42de1285cc78a3cbd07b549c))


### Bug Fixes

* **logistics,inventory:** order mail is matched to orders and shipments by every key ([7eb66f2](https://github.com/mattjenks/cta-skills/commit/7eb66f2e9b1390a77ee7bad975652a95bbdc97e9))
* **logistics:** a package-less status mail moves the order's one open shipment ([f0406ba](https://github.com/mattjenks/cta-skills/commit/f0406baa37dd4bb981f4530de5103427fb95bab5))
* **logistics:** intake moves a shipment by order when mail has no carrier block ([41807bd](https://github.com/mattjenks/cta-skills/commit/41807bda6fb4aaa951f4bf33f572b707984409b7))
* **logistics:** scan maps the intake result to the mail outcome ([6fefc32](https://github.com/mattjenks/cta-skills/commit/6fefc325e32d1449c4d57083b0c80a36c4c5e329))
* **logistics:** scan treats store mail with an order number as order mail ([74e9467](https://github.com/mattjenks/cta-skills/commit/74e9467491135ffc382bb7a49958fdb47080f96f))

## [1.3.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.2.0...logistics-v1.3.0) (2026-12-03)


### Features

* **logistics,inventory:** tags and photo channel in the purchase event ([2534592](https://github.com/mattjenks/cta-skills/commit/253459299a912eba1cdd66680067e44243a30788))

## [1.2.0](https://github.com/mattjenks/cta-skills/compare/logistics-v1.1.0...logistics-v1.2.0) (2026-12-03)


### Features

* **logistics,inventory:** order-mail capture and receipt skills ([a9ef39e](https://github.com/mattjenks/cta-skills/commit/a9ef39e59f487e6bfacbb47c1e12909a54b6d727))
* **logistics,inventory:** purchase event schema and validator ([effb34c](https://github.com/mattjenks/cta-skills/commit/effb34cd50eb1a5d693b7235acf8ea6b3228e92f))
* **logistics:** intake records the shipment part of a purchase event ([355c2d8](https://github.com/mattjenks/cta-skills/commit/355c2d8104cd42168223eb6ccdffb12d0231eff3))
* **logistics:** shipments without a tracking number ([c467cfe](https://github.com/mattjenks/cta-skills/commit/c467cfeae108fc92741372fc010f7373d4fe42de))
* purchase lifecycle from order mail to owner receipt ([66c2999](https://github.com/mattjenks/cta-skills/commit/66c299916480b1e25c40008200a768c9491fe011))


### Bug Fixes

* **inventory:** cap event money at nine digits and isolate failures per pending file ([838511f](https://github.com/mattjenks/cta-skills/commit/838511f3c83d3cb684368d5c06a747c9fee0f9a8))
* **inventory:** isolate test data dirs and surface skipped reports ([8998f90](https://github.com/mattjenks/cta-skills/commit/8998f90b5f3cb53171f47c22e14cec78fa8919f9))
* **inventory:** kindless carrier exceptions show as DELAYED; shipment events clear stale exception kind ([7771345](https://github.com/mattjenks/cta-skills/commit/777134539b23cea7f5cd3dfb7b18a010542e4067))
* **logistics,inventory:** annotate load_event path ([5a884a9](https://github.com/mattjenks/cta-skills/commit/5a884a93ab478879dd891b4d537910cd880a6bb8))
* **logistics:** events-dir command tells scan where to write event files ([a88d56a](https://github.com/mattjenks/cta-skills/commit/a88d56a93d280e0a96e6bdc0f727977ae12734a9))
* **logistics:** intake skips an event id it already applied ([647a9ed](https://github.com/mattjenks/cta-skills/commit/647a9edaf848d06449f7bac0667c4ea04f35390d))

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
