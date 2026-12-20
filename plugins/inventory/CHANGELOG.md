# Changelog

## [0.6.2](https://github.com/mattjenks/cta-skills/compare/inventory-v0.6.1...inventory-v0.6.2) (2026-12-20)


### Bug Fixes

* **inventory:** record filament order lines as filament products ([f9a9c38](https://github.com/mattjenks/cta-skills/commit/f9a9c38afc36eb61e5757ffc1fecea9de65df181))
* **inventory:** record filament order lines as filament products ([ae53015](https://github.com/mattjenks/cta-skills/commit/ae53015462a7da5685992a7f6038a36e6aec4e7d))

## [0.6.1](https://github.com/mattjenks/cta-skills/compare/inventory-v0.6.0...inventory-v0.6.1) (2026-12-13)


### Bug Fixes

* **inventory:** a finish date is a plain date; drop the 'before' precision ([42ba757](https://github.com/mattjenks/cta-skills/commit/42ba7573696d1f3adfc3bc96903245d9f4385a58))
* **inventory:** a finish date is a plain date; drop the 'before' precision ([769074f](https://github.com/mattjenks/cta-skills/commit/769074fc5fd0a54b6c7a09de768663a2962c00a1))
* **inventory:** an order's only package links every unit of each named line ([0baf003](https://github.com/mattjenks/cta-skills/commit/0baf0039543ed1ecf83418e857d19ba1275bb155))
* **inventory:** status report shows each order line once, at its latest status ([3685632](https://github.com/mattjenks/cta-skills/commit/368563204a1343872e8dae99d5e5ab27cc58a708))
* **inventory:** status report shows each order line once, at its latest status ([8b59491](https://github.com/mattjenks/cta-skills/commit/8b59491d945f4eaf6651d255550c98d55b09db00))

## [0.6.0](https://github.com/mattjenks/cta-skills/compare/inventory-v0.5.0...inventory-v0.6.0) (2026-12-11)


### Features

* **inventory:** receiving every item in a shipment closes the shipment ([17c27f8](https://github.com/mattjenks/cta-skills/commit/17c27f8d2cc58f5066da22f675ccae72a294f15e))
* **inventory:** receiving every item in a shipment closes the shipment ([474f89e](https://github.com/mattjenks/cta-skills/commit/474f89e3f60754b489bf2eee2cb9646aecd61858))

## [0.5.0](https://github.com/mattjenks/cta-skills/compare/inventory-v0.4.2...inventory-v0.5.0) (2026-12-07)


### Features

* **inventory:** filaments record Shore hardness; listings show diameter ([5ef44e6](https://github.com/mattjenks/cta-skills/commit/5ef44e6a0c6579473b68f7f745b2a4c7cbf9f3b9))
* **inventory:** filaments record Shore hardness; listings show diameter ([107d804](https://github.com/mattjenks/cta-skills/commit/107d804bb70d227567866ebbd98fda1bdf167dbb))
* **inventory:** printers carry a unique name usable as a ref ([f342a3d](https://github.com/mattjenks/cta-skills/commit/f342a3d0a0eb8605db5bfc64073dbde403fed37c))
* **inventory:** printers carry a unique name usable as a ref ([1da7b99](https://github.com/mattjenks/cta-skills/commit/1da7b998b9f09d29f2099179e3f566d231ced5f5))


### Bug Fixes

* **inventory:** a blank printer name is stored as none ([ce4e87a](https://github.com/mattjenks/cta-skills/commit/ce4e87ac205b6a58a781d7991a1531a395c32f26))
* **inventory:** import checks Shore hardness like the CLI ([cff6ab2](https://github.com/mattjenks/cta-skills/commit/cff6ab2acefc54353a3b81de30e44950195c4398))
* **inventory:** Shore hardness drops leading zeros ([407ab51](https://github.com/mattjenks/cta-skills/commit/407ab513ff5054e564ed5af54e9b1cb3d7773e60))

## [0.4.2](https://github.com/mattjenks/cta-skills/compare/inventory-v0.4.1...inventory-v0.4.2) (2026-12-07)


### Bug Fixes

* **inventory:** number received spools automatically ([88805b0](https://github.com/mattjenks/cta-skills/commit/88805b04c62736f4733c903d30d32f869e9e3bbf))
* **inventory:** number received spools automatically ([255f640](https://github.com/mattjenks/cta-skills/commit/255f64076371baca5ef00893265560a70103a154))

## [0.4.1](https://github.com/mattjenks/cta-skills/compare/inventory-v0.4.0...inventory-v0.4.1) (2026-12-04)


### Bug Fixes

* **inventory:** a name tie stays ambiguous and skips the open-line tier ([525531d](https://github.com/mattjenks/cta-skills/commit/525531deddb7b5a0fa6117622b52907042ac06fe))
* **inventory:** intake matches lines and shipments by name, number and open line ([e6b8f70](https://github.com/mattjenks/cta-skills/commit/e6b8f70152e8b05d9c810582d2538206c2e6b5b7))
* **inventory:** one pending row per ambiguous line, terminal list from lifecycle ([b500a37](https://github.com/mattjenks/cta-skills/commit/b500a377b3a4ec2f92af8b886bc0259180ddedda))
* **inventory:** one unresolved row per ambiguous line whatever the mail event ([f09b771](https://github.com/mattjenks/cta-skills/commit/f09b771813bc837fb6e42fe9b50284de4ee4f995))
* **inventory:** the open-line tier serves shipment linking only ([354a84b](https://github.com/mattjenks/cta-skills/commit/354a84b2f7e79189b0f50e19ce68c4d8bca18870))
* **logistics,inventory:** order mail is matched to orders and shipments by every key ([7eb66f2](https://github.com/mattjenks/cta-skills/commit/7eb66f2e9b1390a77ee7bad975652a95bbdc97e9))
* **logistics:** a package-less status mail moves the order's one open shipment ([f0406ba](https://github.com/mattjenks/cta-skills/commit/f0406baa37dd4bb981f4530de5103427fb95bab5))

## [0.4.0](https://github.com/mattjenks/cta-skills/compare/inventory-v0.3.0...inventory-v0.4.0) (2026-12-03)


### Features

* **inventory:** photo confirmations and in-store receipt photos (task 5) ([0b82e49](https://github.com/mattjenks/cta-skills/commit/0b82e492d29531fc985d144e6c714e60fc775353))
* **inventory:** tag commands and tag filters ([bea5934](https://github.com/mattjenks/cta-skills/commit/bea5934f04aee9eaabce8477d62533db260678f1))
* **inventory:** tag new orders at intake and list untagged lines ([6a71236](https://github.com/mattjenks/cta-skills/commit/6a712368b8d91c6c23c87d8bbb94d35796f25862))
* **inventory:** tag table, tag config and effective tags ([d26f004](https://github.com/mattjenks/cta-skills/commit/d26f0041ac2f8e6cfc785be8d0691dd1b40f6f0b))
* **logistics,inventory:** tags and photo channel in the purchase event ([2534592](https://github.com/mattjenks/cta-skills/commit/253459299a912eba1cdd66680067e44243a30788))

## [0.3.0](https://github.com/mattjenks/cta-skills/compare/inventory-v0.2.0...inventory-v0.3.0) (2026-12-03)


### Features

* **inventory:** intake adds and matches orders from purchase events ([8d3a140](https://github.com/mattjenks/cta-skills/commit/8d3a1406b723fffcb5a31188f35867c88f80f72b))
* **inventory:** status report and digest collector ([b6b5935](https://github.com/mattjenks/cta-skills/commit/b6b593577269db223f7ea9a2b6f4d1d7ff8c0428))
* **inventory:** unit lifecycle and owner receipt commands ([49aaf6c](https://github.com/mattjenks/cta-skills/commit/49aaf6ce27a0bf96f6e6e84bdb744fa76b232ed9))
* **inventory:** units, unit events and backfill ([a53d69f](https://github.com/mattjenks/cta-skills/commit/a53d69ff9f765a8dc0ec1023f2bea173e3f6e419))
* **logistics,inventory:** order-mail capture and receipt skills ([a9ef39e](https://github.com/mattjenks/cta-skills/commit/a9ef39e59f487e6bfacbb47c1e12909a54b6d727))
* **logistics,inventory:** purchase event schema and validator ([effb34c](https://github.com/mattjenks/cta-skills/commit/effb34cd50eb1a5d693b7235acf8ea6b3228e92f))
* purchase lifecycle from order mail to owner receipt ([66c2999](https://github.com/mattjenks/cta-skills/commit/66c299916480b1e25c40008200a768c9491fe011))


### Bug Fixes

* **inventory:** 004 duplicate guard parses on SQLite before 3.47 ([ab9042a](https://github.com/mattjenks/cta-skills/commit/ab9042a477ee2b13b568b45812c0b6c0aeecac19))
* **inventory:** cap event money at nine digits and isolate failures per pending file ([838511f](https://github.com/mattjenks/cta-skills/commit/838511f3c83d3cb684368d5c06a747c9fee0f9a8))
* **inventory:** email ORDERED never follows PROCESSING ([c7325f4](https://github.com/mattjenks/cta-skills/commit/c7325f4ec8307633c64f04aa13578ed69929e155))
* **inventory:** email status never reverts a received unit; owner can re-confirm after DAMAGED ([9befcfd](https://github.com/mattjenks/cta-skills/commit/9befcfd8be93b805e360eb8d146f7661ab0c7510))
* **inventory:** hand-added order lines create one unit per piece ([7eec9b0](https://github.com/mattjenks/cta-skills/commit/7eec9b0fa025a5dec748e90e9da622cac19ab85b))
* **inventory:** intake links inbound only and refuses lossy resolve ([f3005d1](https://github.com/mattjenks/cta-skills/commit/f3005d1b2e843673788eff39517f37a187beb8e6))
* **inventory:** intake resolve accepts the pending row uid ([aa69a33](https://github.com/mattjenks/cta-skills/commit/aa69a3324e2bafc6ea00b9d4e9624fdc59551271))
* **inventory:** isolate test data dirs and surface skipped reports ([8998f90](https://github.com/mattjenks/cta-skills/commit/8998f90b5f3cb53171f47c22e14cec78fa8919f9))
* **inventory:** kindless carrier exceptions show as DELAYED; shipment events clear stale exception kind ([7771345](https://github.com/mattjenks/cta-skills/commit/777134539b23cea7f5cd3dfb7b18a010542e4067))
* **inventory:** no shipment link or pending row for an unshipped order status ([c54d6fb](https://github.com/mattjenks/cta-skills/commit/c54d6fb316224242886e29dcca3f9432bbb5e357))
* **inventory:** order-line spools link to their units; receive no longer doubles a spool ([a8e0cf9](https://github.com/mattjenks/cta-skills/commit/a8e0cf9bc1efe1b5e01d2e87c7cb835823b65b0c))
* **inventory:** status flags an unreadable logistics db ([3a59919](https://github.com/mattjenks/cta-skills/commit/3a59919df4a3c57ff4034ce5379e992d2fd113ac))
* **logistics,inventory:** annotate load_event path ([5a884a9](https://github.com/mattjenks/cta-skills/commit/5a884a93ab478879dd891b4d537910cd880a6bb8))
* **logistics:** events-dir command tells scan where to write event files ([a88d56a](https://github.com/mattjenks/cta-skills/commit/a88d56a93d280e0a96e6bdc0f727977ae12734a9))

## [0.2.0](https://github.com/mattjenks/cta-skills/compare/inventory-v0.1.0...inventory-v0.2.0) (2026-12-01)


### Features

* **inventory:** add, log, update and check skills ([f92551b](https://github.com/mattjenks/cta-skills/commit/f92551b4f5b3ada8f22382e97becdc44435b4222))
* **inventory:** inventory CLI for catalog, spools, stock and links, with undo ([594303b](https://github.com/mattjenks/cta-skills/commit/594303b1eb5c2574a32b487727741bef93541cc3))
* **inventory:** local inventory database for fabrication data ([fe4e47c](https://github.com/mattjenks/cta-skills/commit/fe4e47c7beb590adad7a2599d9a0fc2c225af2e0))
* **inventory:** orders, print jobs and filament usage ([56eb77f](https://github.com/mattjenks/cta-skills/commit/56eb77f5d089fb743b8611c7667008ede17cd20a))
* **inventory:** plugin scaffold and inventory database schema ([1ca3829](https://github.com/mattjenks/cta-skills/commit/1ca38293f077fbfcaccd28d0a254cd8d239b8ab9))
* **inventory:** reports, read-only query, import and export ([70fa5b0](https://github.com/mattjenks/cta-skills/commit/70fa5b0ca9d92f61b5cd5f4b32c1714098fd6bcc))
* **inventory:** usage by filament, equipment and maintenance time ([da0038a](https://github.com/mattjenks/cta-skills/commit/da0038aec462de2932453aee0a0d97f51b52f0d3))


### Bug Fixes

* **inventory:** check every time and date input as ISO 8601 ([7ced690](https://github.com/mattjenks/cta-skills/commit/7ced6903e3c6ffc8883e133cd786b7518ddba366))
* **inventory:** date an undated job so its usage lowers remaining grams ([eefca25](https://github.com/mattjenks/cta-skills/commit/eefca254757f9897858421ccce51d40f2ee7a6cf))

## 0.1.0 — inventory database

* SQLite schema and connection for spools, orders, print jobs and their cross-references.
