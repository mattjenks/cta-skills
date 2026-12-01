# Changelog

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
