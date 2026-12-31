# Changelog

## [0.19.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.18.0...monitor-v0.19.0) (2026-12-31)


### Features

* **fabrication,orders,monitor:** selling answers on designs and print orders in the digest ([dd0c9e3](https://github.com/mattjenks/cta-skills/commit/dd0c9e3c1c708373666a712c051183a0cd8af465))
* **monitor:** print orders section in the digest ([94a7d54](https://github.com/mattjenks/cta-skills/commit/94a7d5425bcfcfbb0335d2e1752ddbb62822807a))


### Bug Fixes

* **hooks:** start hooks and MCP servers on a Python the project cannot choose ([139f3fc](https://github.com/mattjenks/cta-skills/commit/139f3fc1ed5a5ea353c1875d029b4b05d2e5fc96))
* **monitor:** run the newsletters script without the open project's Python ([9e748ca](https://github.com/mattjenks/cta-skills/commit/9e748cacd2d181eb7c648eaf8c7530b3675b6ca9))
* **orders:** leave the order number out of the digest ([81e62e0](https://github.com/mattjenks/cta-skills/commit/81e62e0e9beb95c3d86b136f74af9f7efc54b2fd))

## [0.18.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.17.0...monitor-v0.18.0) (2026-12-26)


### Features

* articles can suggest a rule for the user's principles ([f6597dc](https://github.com/mattjenks/cta-skills/commit/f6597dc8249eb332630063221aefb14a5126a924))
* **core:** add the update-principles skill ([b45b0a1](https://github.com/mattjenks/cta-skills/commit/b45b0a1d86a594c90b7524d9d7d4fc096aff94f7))

## [0.17.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.16.0...monitor-v0.17.0) (2026-12-26)


### Features

* **core:** create-skill reads the user's principles ([8efc0d0](https://github.com/mattjenks/cta-skills/commit/8efc0d09383cd333ea24419ef9f20dc39977c86a))

## [0.16.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.15.0...monitor-v0.16.0) (2026-12-26)


### Features

* **monitor:** document thread pages and the limit of a third ([a0fd9ec](https://github.com/mattjenks/cta-skills/commit/a0fd9eca21f7001ba25cc5b3bf2928faf2e16e40))


### Bug Fixes

* **monitor:** drop a post whose text cannot be decoded ([c7e548c](https://github.com/mattjenks/cta-skills/commit/c7e548c62bb5691ef3d66d968de6fdbfa1cdb640))
* **monitor:** join a reply only when it answers one post ([0be899c](https://github.com/mattjenks/cta-skills/commit/0be899c6d4e4a9f9c03d6841acf3e06a371352ee))
* **monitor:** keep first posts when the thread count cannot be saved ([fe62873](https://github.com/mattjenks/cta-skills/commit/fe62873cbab2b785d93c9c864b26f4e659dab464))
* **monitor:** keep thread reading inside the daily cap and follow pages ([f2f205c](https://github.com/mattjenks/cta-skills/commit/f2f205c5562ace0302e889b04bad913a183e0250))

## [0.15.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.14.0...monitor-v0.15.0) (2026-12-26)


### Features

* **core:** add the init-principles skill ([f19e9d0](https://github.com/mattjenks/cta-skills/commit/f19e9d0d29162436b418c864bfe9e2c680381cf0))

## [0.14.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.13.0...monitor-v0.14.0) (2026-12-25)


### Features

* **monitor:** index the owner's weighted topics and focus threads ([aaf2e99](https://github.com/mattjenks/cta-skills/commit/aaf2e990424a3473ce8e13eaf9c646416e67f04f))
* **monitor:** limit items per source, with 50 a run in all ([9f4d680](https://github.com/mattjenks/cta-skills/commit/9f4d680ee2d03c39c69737b33a79a1dc48788493))
* **monitor:** score articles against the owner's topics ([24fd9b6](https://github.com/mattjenks/cta-skills/commit/24fd9b6e38ff4f77848f0bbb0c384cabab3ac2c5))
* **monitor:** teach the scoring prompts the owner's topics ([43d1cf5](https://github.com/mattjenks/cta-skills/commit/43d1cf552df2b788789a37511a3c35b4bdcf8b38))


### Bug Fixes

* **monitor:** keep a focus item that has a ticked sub-item ([876a5cf](https://github.com/mattjenks/cta-skills/commit/876a5cf7b2870d60b542c502564cdc019487780e))
* **monitor:** let a topic fit keep evidence and carry on to the last steps ([53c9e12](https://github.com/mattjenks/cta-skills/commit/53c9e1268b48619174e6652aa772a9c81f0429bb))
* **monitor:** never leave an article that came by mail waiting ([1bdbb1f](https://github.com/mattjenks/cta-skills/commit/1bdbb1ff7f2898b65e7db65ad0ab12df26bb5ea3))
* **monitor:** task 2 amendment, read a topic weight in any letter case ([43562eb](https://github.com/mattjenks/cta-skills/commit/43562ebcd2b502db0dc68d929893768084e459cd))

## [0.13.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.12.0...monitor-v0.13.0) (2026-12-25)


### Features

* **monitor:** read posts by configured people from X ([e573b4d](https://github.com/mattjenks/cta-skills/commit/e573b4dcc64e25a2064cdbfe1f3fd2939891a107))
* **monitor:** score X posts and keep none of their text ([884c9ec](https://github.com/mattjenks/cta-skills/commit/884c9ec37712024f7a01a5cbd1ed3c4633880e3b))


### Bug Fixes

* **monitor:** match X posts by account id, looked up once ([f53138a](https://github.com/mattjenks/cta-skills/commit/f53138a43ba2fb2a2f234f4889887274d0bdeb56))
* **monitor:** no false line in a quiet week, no crash on an unwritable state file ([0982607](https://github.com/mattjenks/cta-skills/commit/09826079bbb65b29c653a4373d70838068632a39))
* **monitor:** read no posts when old post text cannot be removed ([cdbdd7c](https://github.com/mattjenks/cta-skills/commit/cdbdd7c86c4345934f75fad6d42363fb900bde65))

## [0.12.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.11.0...monitor-v0.12.0) (2026-12-25)


### Features

* **monitor,research:** group research topics by source ([d3d8517](https://github.com/mattjenks/cta-skills/commit/d3d8517e82478982db905160d0d467546e15e20b))
* **monitor:** group research topics by source and read RSS and Atom feeds ([6abbf00](https://github.com/mattjenks/cta-skills/commit/6abbf006a6f9a2f29e17e2733651680708a888d3))
* **monitor:** read RSS and Atom feeds as research sources ([7eacf1a](https://github.com/mattjenks/cta-skills/commit/7eacf1a794597a6a86d4e0936b64492a94acad4b))
* **monitor:** run feeds in the morning digest ([cb8041c](https://github.com/mattjenks/cta-skills/commit/cb8041cf2fbc5e87c8c5f771b5de8abd41c2f2d7))
* **monitor:** score each feed item once ([c80a9a5](https://github.com/mattjenks/cta-skills/commit/c80a9a5b8080d10e0a13f59accf9389f524a3c35))


### Bug Fixes

* **monitor:** file mail when seen.json is damaged and no feed was read ([2dcae45](https://github.com/mattjenks/cta-skills/commit/2dcae4507689ff961d6f0ffd9518592569e9807d))
* **monitor:** keep the shortlist check before the empty feed exit ([bf5882a](https://github.com/mattjenks/cta-skills/commit/bf5882a6cb8ba10a23c19173a4d5b8e71baf5eb0))

## [0.11.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.10.0...monitor-v0.11.0) (2026-12-25)


### Features

* **monitor:** show a Gmail search under an email-only article ([e012565](https://github.com/mattjenks/cta-skills/commit/e012565b3d4a9032a343b67d7e9fd087a72fab56))
* **monitor:** show a Gmail search under email-only articles in the digest ([e3b69bc](https://github.com/mattjenks/cta-skills/commit/e3b69bcbf8bb3fbca6b42165e3340ee6ba330fa9))


### Bug Fixes

* **monitor:** keep words apart when an email subject has odd spaces ([8da101e](https://github.com/mattjenks/cta-skills/commit/8da101e60450f3e388db274e7db790aec4970ef2))

## [0.10.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.9.2...monitor-v0.10.0) (2026-12-22)


### Features

* **monitor:** show today's and previous research topics in the digest (task 5) ([39f60a3](https://github.com/mattjenks/cta-skills/commit/39f60a33cc5a5af88f3e713fd2344c4e0e21e3d2))
* **monitor:** store newsletter picks in the research database and link the article itself (task 4) ([bd978f9](https://github.com/mattjenks/cta-skills/commit/bd978f9739de328830d95894aa7d67d1a7045d3e))


### Bug Fixes

* **monitor:** name the store failure, the actions exit and the link rule in newsletters (task 4) ([6370d37](https://github.com/mattjenks/cta-skills/commit/6370d37bf4f64fb9e234d9acd69c845b5a55db03))
* **monitor:** show research titles up to 300 characters ([d1c245b](https://github.com/mattjenks/cta-skills/commit/d1c245bdb0f084e8f0cae4b05b799435dce1f566))
* **research,monitor:** encode spaces in article links so the digest links them ([7842bd5](https://github.com/mattjenks/cta-skills/commit/7842bd534d72efd3177ac65f2464598feddffa21))

## [0.9.2](https://github.com/mattjenks/cta-skills/compare/monitor-v0.9.1...monitor-v0.9.2) (2026-12-21)


### Bug Fixes

* **monitor:** shortlist newsletter articles scoring 7 or more ([0ae9f3b](https://github.com/mattjenks/cta-skills/commit/0ae9f3be5db05bc073ff868a7dec31783dac1bf9))
* **monitor:** shortlist newsletter articles scoring 7 or more ([d1400b8](https://github.com/mattjenks/cta-skills/commit/d1400b86415d30138cfc764e260c8a99f303c5ec))

## [0.9.1](https://github.com/mattjenks/cta-skills/compare/monitor-v0.9.0...monitor-v0.9.1) (2026-12-21)


### Bug Fixes

* **monitor:** score every need an article serves and keep the best ([1eb18d4](https://github.com/mattjenks/cta-skills/commit/1eb18d48b07754edafc5e7765169228856c1dae5))
* **monitor:** score every need an article serves and keep the best ([953002e](https://github.com/mattjenks/cta-skills/commit/953002e25c6d62818504c550b47b5db842b78150))

## [0.9.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.8.5...monitor-v0.9.0) (2026-12-21)


### Features

* **monitor:** shortlist newsletter articles scoring 8 or more, grouped by need ([1442550](https://github.com/mattjenks/cta-skills/commit/1442550f420caeadbbdb42a8a5624bf608a34941))
* **monitor:** shortlist newsletter articles scoring 8 or more, grouped by need ([ea628af](https://github.com/mattjenks/cta-skills/commit/ea628af8f74e1ce7945c345263db3a08bcd2e7fd))


### Bug Fixes

* **monitor:** read an email-linked newsletter article from its summary ([52d964f](https://github.com/mattjenks/cta-skills/commit/52d964f5a7a33307efc8950f66779e6aad122d83))

## [0.8.5](https://github.com/mattjenks/cta-skills/compare/monitor-v0.8.4...monitor-v0.8.5) (2026-12-21)


### Bug Fixes

* **monitor:** link a newsletter article to its email when its link names another page ([81b9cf9](https://github.com/mattjenks/cta-skills/commit/81b9cf9ea3a43569d3724f8ff17d363de4803c2e))
* **monitor:** link newsletter articles to their email when the link names another page ([30de5f4](https://github.com/mattjenks/cta-skills/commit/30de5f4f3a099df115ced685297a87b3ccb376c0))

## [0.8.4](https://github.com/mattjenks/cta-skills/compare/monitor-v0.8.3...monitor-v0.8.4) (2026-12-21)


### Bug Fixes

* **monitor:** catch reused newsletter links and score against the strongest need ([d436a3a](https://github.com/mattjenks/cta-skills/commit/d436a3ae12fd825ed4adcc6623571de0050a987b))

## [0.8.3](https://github.com/mattjenks/cta-skills/compare/monitor-v0.8.2...monitor-v0.8.3) (2026-12-21)


### Bug Fixes

* **monitor:** read newsletter links on any site ([58fa35d](https://github.com/mattjenks/cta-skills/commit/58fa35dc003fb8ad9088c7352017527ed950a051))
* **monitor:** read newsletter links on any site ([9266a87](https://github.com/mattjenks/cta-skills/commit/9266a8795d80966805bc32e4244afc7cfa2b5e9a))

## [0.8.2](https://github.com/mattjenks/cta-skills/compare/monitor-v0.8.1...monitor-v0.8.2) (2026-12-21)


### Bug Fixes

* **monitor:** list newsletter articles instead of copying mail bodies ([780db95](https://github.com/mattjenks/cta-skills/commit/780db95aa680343c326cb08c36c2782d2dca538d))
* **monitor:** list newsletter articles instead of copying mail bodies ([8268faa](https://github.com/mattjenks/cta-skills/commit/8268faa34bb65d505fcfcc4948a981ae66504efc))

## [0.8.1](https://github.com/mattjenks/cta-skills/compare/monitor-v0.8.0...monitor-v0.8.1) (2026-12-20)


### Bug Fixes

* **monitor:** collect newsletters with one fetch agent per five threads ([2c8c934](https://github.com/mattjenks/cta-skills/commit/2c8c9342f095ff609f04aa40b82a2abff66843b0))
* **monitor:** collect newsletters with one fetch agent per five threads ([99c6efe](https://github.com/mattjenks/cta-skills/commit/99c6efed4ce732955264ee7e95430c2970a267ca))

## [0.8.0](https://github.com/mattjenks/cta-skills/compare/monitor-v0.7.3...monitor-v0.8.0) (2026-12-20)


### Features

* **monitor:** index open needs and built work for newsletter scoring ([8b7e03a](https://github.com/mattjenks/cta-skills/commit/8b7e03ace487080043fc2635f19549cbc90cb0fd))
* **monitor:** newsletter insights in the morning digest; logistics archive marks read ([d34d460](https://github.com/mattjenks/cta-skills/commit/d34d460bfc60aa94d206308490e74c77c12deb0a))
* **monitor:** newsletters collector skill and scoring prompts ([cf40897](https://github.com/mattjenks/cta-skills/commit/cf408977e66820597f3d10e8d089f5da74a2d77e))
* **monitor:** parse newsletter mail into candidate items ([ff32ab4](https://github.com/mattjenks/cta-skills/commit/ff32ab4370ddaa8620545cd2f6e11d184eec702b))
* **monitor:** render the Worth your time digest section ([1b44aca](https://github.com/mattjenks/cta-skills/commit/1b44aca6766e8f4a411812a2d6620d6dc56feee4))
* **monitor:** run newsletters in the morning digest and file after delivery ([62ded14](https://github.com/mattjenks/cta-skills/commit/62ded143d6bdbb97de3b893e35071c91c6039836))
* **monitor:** shortlist, merge and filing records for newsletters ([e1c92e0](https://github.com/mattjenks/cta-skills/commit/e1c92e0f20dbebb9bc63a370fd3b0f47a68fa485))


### Bug Fixes

* **monitor:** drop later twin issues and report usage errors as JSON ([ec885e3](https://github.com/mattjenks/cta-skills/commit/ec885e311046f86d6f12e834c55d04cdbeb7b660))
* **monitor:** file and render newsletters only when newsletters.json exists ([6bde082](https://github.com/mattjenks/cta-skills/commit/6bde082739ea11769ed99169cf1bb5678f7ee9b3))
* **monitor:** index prints filtered roots; newsletters skill indexes in Score ([43d8a2c](https://github.com/mattjenks/cta-skills/commit/43d8a2ce3eb70d571b216316665f256befe3c4df))
* **monitor:** keep issue needs, drop items with no read, match gigatech case-blind ([eab5d25](https://github.com/mattjenks/cta-skills/commit/eab5d25fb58ef98c596ec6a48df799479378bfb5))
* **monitor:** keep reply out of the newsletters skill body ([fce5a6b](https://github.com/mattjenks/cta-skills/commit/fce5a6b7dc671d90a534f8b8d92d9b2164dd63ce))
* **monitor:** show a focus need without an empty project in the digest ([1837edb](https://github.com/mattjenks/cta-skills/commit/1837edb4eaf0f2bb7a8d0a7c6057815e1a9e4554))
* **monitor:** validate triage replies and report bad triage files ([df4b3cc](https://github.com/mattjenks/cta-skills/commit/df4b3ccf15485a2e81c1fdcfd495524a2d0941fa))
* **monitor:** write an ok false envelope on failure, pass the item id, explain issue needs ([5a76d9b](https://github.com/mattjenks/cta-skills/commit/5a76d9b7e64abfb97abf54a100d7c9c725dca8f5))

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
