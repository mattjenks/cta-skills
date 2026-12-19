# Changelog

## [0.7.3](https://github.com/mattjenks/cta-skills/compare/monitor-v0.7.2...monitor-v0.7.3) (2026-12-19)


### Bug Fixes

* **monitor:** link digest item rows to their package's tracking page ([f8f2040](https://github.com/mattjenks/cta-skills/commit/f8f20409bb262b48bdb233a48ec1b19c0d0f095e))
* **monitor:** link digest item rows to their package's tracking page ([f2dbb10](https://github.com/mattjenks/cta-skills/commit/f2dbb10e667b9e81efaf178a51e4e369c1eda12c))
* **monitor:** link item rows whose package has left the board ([5582fdf](https://github.com/mattjenks/cta-skills/commit/5582fdfae1fb31c88c600c978c1c6bbfb3774f5b))

## [0.7.2](https://github.com/mattjenks/cta-skills/compare/monitor-v0.7.1...monitor-v0.7.2) (2026-12-11)


### Bug Fixes

* **monitor:** digest names every blocked refresh row and marks it in the tables ([14ad387](https://github.com/mattjenks/cta-skills/commit/14ad38758e5fc4779a5f9b5d37847830f93db358))
* stale package rows in the daily digest (refresh waits, Chrome retry, blocked rows surfaced) ([548ab50](https://github.com/mattjenks/cta-skills/commit/548ab501ccdbaf54e5fbd28befbe98fac033f77e))

## [0.7.1](https://github.com/mattjenks/cta-skills/compare/monitor-v0.7.0...monitor-v0.7.1) (2026-12-06)


### Bug Fixes

* **monitor:** tidy keeps only the latest copy of the newest day ([8a3bc5b](https://github.com/mattjenks/cta-skills/commit/8a3bc5b07b2fe94fc580347e9424be02d564b862))
* **monitor:** tidy keeps only the latest copy of the newest day ([b654704](https://github.com/mattjenks/cta-skills/commit/b654704a20ed4288c6c88a8247dddced1f03f032))
* **monitor:** tidy trashes again; summary view carries no labelIds ([3e8a148](https://github.com/mattjenks/cta-skills/commit/3e8a14834aafb199023de963ff7201b56b5aa634))
* **monitor:** tidy trashes again; summary view carries no labelIds ([39f67c1](https://github.com/mattjenks/cta-skills/commit/39f67c1bcd93f489bdae96dfb06d2acc2aeaee5a))

## [0.7.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.6.0...monitor-v0.7.0) (2026-12-04)


### Features

* digest and weekly report subjects are a name and a date; tidy matches both formats ([38d2e37](https://github.com/mattjenks/cta-skills/commit/38d2e37b6912f02a18624a5367215de56865695e))
* **monitor:** tidy skill; scheduled tasks opt in to trashing older copies ([2e1aaaa](https://github.com/mattjenks/cta-skills/commit/2e1aaaa90c193bcc03475731b7ba6d1a2deaca40))
* **monitor:** tidy step trashes older digests and weekly reports; plain subjects ([0206115](https://github.com/mattjenks/cta-skills/commit/02061158853788557b038e5ab69084b4587aebe7))
* **monitor:** tidy.py picks older digests and weekly reports to trash ([bb8d3e9](https://github.com/mattjenks/cta-skills/commit/bb8d3e9ac4aa710ff15e30dbafd708965ddb18e4))


### Bug Fixes

* **monitor:** tidy ignores future-dated subjects; a missing labelIds is kept ([4294cb9](https://github.com/mattjenks/cta-skills/commit/4294cb99376fa672248b2f1ba601ea3fbec9dd5f))
* **monitor:** tidy skill names the summary view and reports no candidates ([f38ad29](https://github.com/mattjenks/cta-skills/commit/f38ad2954163eb45a4c7b6e8469f5422b759db01))
* **monitor:** tidy's digest search finds old and new subjects ([28010c2](https://github.com/mattjenks/cta-skills/commit/28010c243a2e1538a2462a698ea2accb36ab6efc))

## [0.6.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.5.0...monitor-v0.6.0) (2026-12-04)


### Features

* **logistics,monitor:** unattended carrier-page refresh and parcel destinations ([aa2193e](https://github.com/mattjenks/cta-skills/commit/aa2193ee5d618a11627540aae3abdd238e5d9800))
* **monitor:** digest refreshes carrier pages before the board ([ce63ee3](https://github.com/mattjenks/cta-skills/commit/ce63ee3045822bfbf3d49f9691ef9f7806b7da03))
* **monitor:** Problems line when the carrier refresh failed ([4aabdbd](https://github.com/mattjenks/cta-skills/commit/4aabdbd657b0d4604e23957f13471af9a1b11687))
* **monitor:** To column for packages sent ([c2c5a44](https://github.com/mattjenks/cta-skills/commit/c2c5a44b18bc338ca162626a58b340440f4a2219))

## [0.5.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.4.0...monitor-v0.5.0) (2026-12-03)


### Features

* **monitor:** schedule the weekly report task ([a26a97b](https://github.com/mattjenks/cta-skills/commit/a26a97b3bb57f3f021a34980160f1025266fd1e6))
* **monitor:** weekly-report controller ([452ced6](https://github.com/mattjenks/cta-skills/commit/452ced6a7592c9428b359d24b34ba59e255e5fed))


### Bug Fixes

* **monitor:** weekly-report skill avoids the send_message token ([0060ce6](https://github.com/mattjenks/cta-skills/commit/0060ce68d7b4ded04368de7b3f942f41364c7e21))

## [0.4.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.3.0...monitor-v0.4.0) (2026-12-03)


### Features

* **inventory:** tag new orders at intake and list untagged lines ([6a71236](https://github.com/mattjenks/cta-skills/commit/6a712368b8d91c6c23c87d8bbb94d35796f25862))

## [0.3.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.2.0...monitor-v0.3.0) (2026-12-03)


### Features

* **monitor:** digest purchase sections ([d9c9035](https://github.com/mattjenks/cta-skills/commit/d9c9035218854507994b8c120dc075bd516e19ee))
* purchase lifecycle from order mail to owner receipt ([66c2999](https://github.com/mattjenks/cta-skills/commit/66c299916480b1e25c40008200a768c9491fe011))


### Bug Fixes

* **monitor:** digest keeps arrived outbound rows and defangs bare links ([ccb1eec](https://github.com/mattjenks/cta-skills/commit/ccb1eec52d723226505c42420d4624c0c073bb3b))

## [0.2.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.1.0...monitor-v0.2.0) (2026-12-02)


### Features

* **monitor:** digest controller renders collectors and delivers ([a3c8406](https://github.com/mattjenks/cta-skills/commit/a3c8406916b58c0fa0d392882658f58cff232f5b))
* **monitor:** releases collector and watch list ([a605672](https://github.com/mattjenks/cta-skills/commit/a6056720d9dbb0be8e8dc815ddd0d0c5ec953273))
* **monitor:** task 6 schedule skill owns the digest tasks ([c97ee75](https://github.com/mattjenks/cta-skills/commit/c97ee750a90c3dab611c24c0efbd8e67519099ff))


### Bug Fixes

* **monitor:** digest carries on when releases check fails ([3998cf4](https://github.com/mattjenks/cta-skills/commit/3998cf4c2bf5b020400a01927eab043770746ee2))
* **monitor:** keep a collector's own errors when its body is malformed ([b0239ea](https://github.com/mattjenks/cta-skills/commit/b0239ea8420e3b5c8bdb25a8a5f00b389ca9b33d))
* **monitor:** list a failed repo once and drop the redundant ok-false line ([727cd72](https://github.com/mattjenks/cta-skills/commit/727cd72ae802e45450adfed60b0fc874f12472c2))
* **monitor:** task 6 keep the digest prompt free of subagent wording ([0299d2f](https://github.com/mattjenks/cta-skills/commit/0299d2fd67855a678d65c2311072c97c622e84a3))

## 0.1.0 — monitor

- Plugin scaffold, the releases collector and the watch list.
