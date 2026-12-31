# Changelog

## [0.22.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.21.0...fabrication-v0.22.0) (2026-12-31)


### Features

* **fabrication,orders,monitor:** selling answers on designs and print orders in the digest ([dd0c9e3](https://github.com/mattjenks/cta-skills/commit/dd0c9e3c1c708373666a712c051183a0cd8af465))
* **fabrication:** record whether a design may be sold ([6dd17b1](https://github.com/mattjenks/cta-skills/commit/6dd17b197d3dfb15bd6ed18e14476595664fa68b))
* **fabrication:** sell skill and closeout question ([f8366c6](https://github.com/mattjenks/cta-skills/commit/f8366c6a03e1b3044eca0d5af582ca541a17fe07))


### Bug Fixes

* **fabrication:** never let one reply answer two closeout questions ([148afff](https://github.com/mattjenks/cta-skills/commit/148afffdb0135b5ea705979e54fad05e88841108))
* **fabrication:** start hooks and servers without the open project's Python ([bfeb7af](https://github.com/mattjenks/cta-skills/commit/bfeb7af7449a4ec7759aae4de8aa9447a1dc6bb2))
* **hooks:** start hooks and MCP servers on a Python the project cannot choose ([139f3fc](https://github.com/mattjenks/cta-skills/commit/139f3fc1ed5a5ea353c1875d029b4b05d2e5fc96))

## [0.21.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.20.1...fabrication-v0.21.0) (2026-12-31)


### Features

* **fabrication:** add the files skill ([2a12c85](https://github.com/mattjenks/cta-skills/commit/2a12c85168d8b7d8d743d9ff2ffc7a8d665cb947))
* **fabrication:** mark, check and open final files ([1c7810f](https://github.com/mattjenks/cta-skills/commit/1c7810fe36eb85006850c36513ef6f4eb2b9be51))
* **orders:** track 3D print orders, with final files, zipped backups and masked telemetry ([cbc5ae8](https://github.com/mattjenks/cta-skills/commit/cbc5ae8240f0539feccd6f812becb06b61bd5560))


### Bug Fixes

* **fabrication:** keep the final photos wording the contract needs ([f8afbac](https://github.com/mattjenks/cta-skills/commit/f8afbac55f4b438160c3bc5826951737986b44c8))

## [0.20.1](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.20.0...fabrication-v0.20.1) (2026-12-29)


### Bug Fixes

* **fabrication:** closeout exports the final photos without asking ([30afded](https://github.com/mattjenks/cta-skills/commit/30afdedcd2d6cdbbc892cec0a40846d3ed3ab779))
* **fabrication:** closeout exports the final photos without asking ([fe2a9d1](https://github.com/mattjenks/cta-skills/commit/fe2a9d199265b528b120e3759142a813a245fe27))

## [0.20.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.19.0...fabrication-v0.20.0) (2026-12-27)


### Features

* **fabrication:** blender detail-find and detail-fix commands ([784d3a1](https://github.com/mattjenks/cta-skills/commit/784d3a17bf8ccb2950b403c47969be48f6815492))
* **fabrication:** delete the specks a trim cuts loose (task 2) ([e50139e](https://github.com/mattjenks/cta-skills/commit/e50139e470c053a79c7c61e99b3f66c990c57d11))
* **fabrication:** detail-find and detail-fix in Blender ([a3bae43](https://github.com/mattjenks/cta-skills/commit/a3bae436f7231a7eb6e4e8c4499480655792da16))
* **fabrication:** fill under a small overhang (task 2) ([dca149e](https://github.com/mattjenks/cta-skills/commit/dca149e2316a89c302ada4ccc85617faf8a03d39))
* **fabrication:** find and fix fragile details on any model ([c16108e](https://github.com/mattjenks/cta-skills/commit/c16108ef933c2e4a1068725abbef6903509cdf2f))
* **fabrication:** find weak and hanging details on a mesh (task 1) ([2fcf455](https://github.com/mattjenks/cta-skills/commit/2fcf455249463d76b9f3728214d9eca4df500e9b))
* **fabrication:** flatten a weak tip from a smoother body (task 2) ([889eaac](https://github.com/mattjenks/cta-skills/commit/889eaacbc09d2d99333be8094cd005fadc9e85c8))
* **fabrication:** prove that a detail fix changed nothing else (task 3) ([01a4043](https://github.com/mattjenks/cta-skills/commit/01a4043558d9c62b400dbbb711bbea99c3205fd7))
* **fabrication:** record where each fix may have changed the surface (task 2) ([de2fa5b](https://github.com/mattjenks/cta-skills/commit/de2fa5b853dd60b348f25c728ce84b169d8b1128))
* **fabrication:** refuse a fix that does not suit a spot (task 2) ([e90437e](https://github.com/mattjenks/cta-skills/commit/e90437ef8608c5ab94f0d4c181029a40bc683073))
* **fabrication:** thicken a slender part, a neck or a tip (task 2) ([e3644c4](https://github.com/mattjenks/cta-skills/commit/e3644c48c6525048ba65ae75b704ac7006193644))
* **fabrication:** write the shape that prints a weak detail solid (task 2) ([3af748e](https://github.com/mattjenks/cta-skills/commit/3af748e8bc6226926c474dd436e250f8c6799102))


### Bug Fixes

* **fabrication:** a fix leaves no new loose bits or voids (task 2) ([2f3c27f](https://github.com/mattjenks/cta-skills/commit/2f3c27fa1b2b44214a1ccccecba133d0e031ae9f))
* **fabrication:** a flat face counts only with material behind it, from 10 mm2 ([56859cf](https://github.com/mattjenks/cta-skills/commit/56859cf3dbfd60bf1f42d4cc43b70751ce0588b4))
* **fabrication:** a neck holds at least 20 mm3 (task 1) ([11f0da4](https://github.com/mattjenks/cta-skills/commit/11f0da43de76b414ee6c649729892f49921557e2))
* **fabrication:** a solid spot changed only when its own shape holds something ([3ed1a34](https://github.com/mattjenks/cta-skills/commit/3ed1a34375730fe59729345493af0780a4d3da18))
* **fabrication:** bound the grids for fill and tool volume (task 2) ([4d90f41](https://github.com/mattjenks/cta-skills/commit/4d90f41bdf70b2ab2cc76c335214abb15c1f6154))
* **fabrication:** clean full views of a detail fix and a 0.1 mm check limit ([e202809](https://github.com/mattjenks/cta-skills/commit/e20280905c5f062560b683d0e2384484b11a4310))
* **fabrication:** each deleted bit adds its own region (task 2) ([c96c43a](https://github.com/mattjenks/cta-skills/commit/c96c43a40630a52957809e778cb619114a01f37d))
* **fabrication:** flatten only what stands near its relief off the body (task 2) ([2fbe2e0](https://github.com/mattjenks/cta-skills/commit/2fbe2e0e1de353da20ddd503356e9f9c64392f33))
* **fabrication:** keep an unchanged thicken spot in weak, and report the thickness reached ([7c7a998](https://github.com/mattjenks/cta-skills/commit/7c7a998054cb616bcda46a0398dad8f2a0cbbb87))
* **fabrication:** keep one entry per spot when joining to the limit (task 2) ([97ebbc1](https://github.com/mattjenks/cta-skills/commit/97ebbc1de87e3e65f9cb927e4b941f20d7eb19a4))
* **fabrication:** keep patches apart and join only to the spot limit (task 1) ([0c2e68a](https://github.com/mattjenks/cta-skills/commit/0c2e68a1e8b82cf95dd20b5a651c1ecc0e3327d4))
* **fabrication:** one piece beyond a neck must hold 20 mm3 (task 2) ([20b8c51](https://github.com/mattjenks/cta-skills/commit/20b8c517a9a6ad672b401291dfd4b2c710f12cac))
* **fabrication:** raise for a fix that is not built (task 2) ([e6ff58a](https://github.com/mattjenks/cta-skills/commit/e6ff58a2f25cd7d7bbb254131c85896f1f93143f))
* **fabrication:** refuse a spot before its region grids are made (task 2) ([ae5a500](https://github.com/mattjenks/cta-skills/commit/ae5a5003f5634df00c1d53a10d38b3838ca70788))
* **fabrication:** refuse faces that point the wrong way, and a Boolean that did not run ([206b3a3](https://github.com/mattjenks/cta-skills/commit/206b3a37857282b7373491a55b04a0baddf1e27b))
* **fabrication:** report a capped measuring mesh as fine detail skipped (task 2) ([cbb02f0](https://github.com/mattjenks/cta-skills/commit/cbb02f06f1c73b8432c69078ba12c1a618f865fa))
* **fabrication:** smooth fills, and no flatten into a flat face ([a645cae](https://github.com/mattjenks/cta-skills/commit/a645cae1fa94caba801734e1d0f35d8b02174375))
* **fabrication:** write the solid shape only when the check passes ([8cd410f](https://github.com/mattjenks/cta-skills/commit/8cd410fee5816376fd46df8c7a3861a49ce9cb45))

## [0.19.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.18.0...fabrication-v0.19.0) (2026-12-26)


### Features

* **fabrication:** compare cut pieces with the uncut model ([cc5d7d6](https://github.com/mattjenks/cta-skills/commit/cc5d7d6ba951949828fe55dcda2c64e3feb61be5))
* **fabrication:** cut a model with flat faces and check it against the original ([bc2e8cf](https://github.com/mattjenks/cta-skills/commit/bc2e8cfa117e4358db991252f0afb4a35de0eda3))
* **fabrication:** cut one part off a mesh with flat faces ([0168a06](https://github.com/mattjenks/cta-skills/commit/0168a06c97e1343b75f881e1d389cfcdc539b20c))
* **fabrication:** cut-preview, cut and cut-check commands ([815bdb8](https://github.com/mattjenks/cta-skills/commit/815bdb87e9aed38a26f3ed93789567e4d7ce46a9))
* **fabrication:** cut-preview, cut and cut-check ops ([253f8c4](https://github.com/mattjenks/cta-skills/commit/253f8c42c06f0f33310db04d1364e550dfb61d29))
* **fabrication:** matching holes and paint at a cut ([4f9267e](https://github.com/mattjenks/cta-skills/commit/4f9267e1cb30c1559598cd44db25d341234aa4e0))
* **fabrication:** run the surface, piece, overlap and swing checks in cut-preview ([a9a1aac](https://github.com/mattjenks/cta-skills/commit/a9a1aac387bcefd484a02097157425b7bb9125ee))


### Bug Fixes

* **fabrication:** accept a spot only with the plan its report was made with ([eaa63c3](https://github.com/mattjenks/cta-skills/commit/eaa63c36fdc0a73c57091b3feb175d338de961a7))
* **fabrication:** build holes into the cut face instead of a boolean ([d092710](https://github.com/mattjenks/cta-skills/commit/d092710fc2642d11dd0f0af4ac7a407971d85f4a))
* **fabrication:** count a surface that touches itself along an edge as closed ([d3f5551](https://github.com/mattjenks/cta-skills/commit/d3f5551aa5e095acd266edecc6723810b975f748))
* **fabrication:** delete the mask folder when Blender is killed ([f2a84c5](https://github.com/mattjenks/cta-skills/commit/f2a84c5e6c72c7a8469b31160fbf4fef982a0271))
* **fabrication:** give each cut color its own assignment ([58034d9](https://github.com/mattjenks/cta-skills/commit/58034d9ffe8aaeed50eeda820eb1fa83b7fb11ff))
* **fabrication:** keep the joint when a spot is accepted and tighten the cut step ([65a0327](https://github.com/mattjenks/cta-skills/commit/65a032720ae339d83fc1f7ec1fa21eb8446c522b))
* **fabrication:** keep the sample grid fine on meshes over a million triangles ([f557a20](https://github.com/mattjenks/cta-skills/commit/f557a20cea4e1bcf6f189dc3d456f0631b67bded))
* **fabrication:** keep the sample grid fine on meshes with many small triangles ([3d4c9e7](https://github.com/mattjenks/cta-skills/commit/3d4c9e7624a2848fd110f8d2bf0115c0bbb4f490))
* **fabrication:** move paint patches that straddle the band on coarse triangles ([d2b8ad6](https://github.com/mattjenks/cta-skills/commit/d2b8ad63b67c0c43fb201ad1c395b3ae28292073))
* **fabrication:** record piece roles at a cut and number spots as #n ([cb1bcaf](https://github.com/mattjenks/cta-skills/commit/cb1bcaf2ff45469949db978dde8d42622b2a09b1))
* **fabrication:** refuse a cut or check of a .blend that export would reshape ([a464a49](https://github.com/mattjenks/cta-skills/commit/a464a49a93a4a9ae364232d2fa8ba174132b6e37))
* **fabrication:** refuse a cut or check of a .blend with shape keys ([70f5048](https://github.com/mattjenks/cta-skills/commit/70f5048842f4589dd299e3c61d6e6ea334bf0171))
* **fabrication:** refuse a cut or check of a .blend with unapplied modifiers ([35a0d62](https://github.com/mattjenks/cta-skills/commit/35a0d624ba1f323ecf0bb2160afa612b77f6a343))
* **fabrication:** refuse a hole that would hold other surface ([91f32f6](https://github.com/mattjenks/cta-skills/commit/91f32f6941f3d4b0596fac379ace685368892c66))
* **fabrication:** refuse a moving joint whose range has equal ends ([002f43b](https://github.com/mattjenks/cta-skills/commit/002f43bb424847b948093518bd3dfa286931cdb5))
* **fabrication:** refuse an idle cut face and keep loose lumps with the part ([1396171](https://github.com/mattjenks/cta-skills/commit/1396171736a84ca7d6d406d26fc2da8725039aee))
* **fabrication:** report each outline area and heal only for possible folds ([58d5726](https://github.com/mattjenks/cta-skills/commit/58d5726eb52a182d6281b6f9246d15b2d32c7326))
* **fabrication:** show the wall left in hundredths and make the preview part gold ([78306da](https://github.com/mattjenks/cta-skills/commit/78306dac430fad4ee75aa30d9f1d9e2d326fed53))

## [0.18.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.17.1...fabrication-v0.18.0) (2026-12-24)


### Features

* **fabrication:** build and edit painted multi-plate projects ([6bcac6f](https://github.com/mattjenks/cta-skills/commit/6bcac6faf642b7a29b8ea3ecd89000ac62c6058b))


### Bug Fixes

* **fabrication:** keep a filament's own values and widen the crash check ([67bbff4](https://github.com/mattjenks/cta-skills/commit/67bbff438e63b8bd5a3193a713658b55e4a3e18d))
* **fabrication:** match kept filament values by their owner ([01bdcec](https://github.com/mattjenks/cta-skills/commit/01bdcec09a798374aa07c391ca9f8176300670c3))
* **fabrication:** merge main and refuse a file that would crash the slicer ([30e5357](https://github.com/mattjenks/cta-skills/commit/30e535721478dba3ef39ae2a9268ae372ecd1f0f))
* **fabrication:** read the include files of a Bambu preset ([05e7e6e](https://github.com/mattjenks/cta-skills/commit/05e7e6e2457d1113370c2933eb539592c2312837))

## [0.17.1](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.17.0...fabrication-v0.17.1) (2026-12-23)


### Bug Fixes

* **fabrication:** apply height ranges to every object and avoid the crash-alert hang ([8621cbe](https://github.com/mattjenks/cta-skills/commit/8621cbe82861f1b69234251305bda76a6d4c9851))
* **fabrication:** ask for the material instead of slicing as PLA ([4e36273](https://github.com/mattjenks/cta-skills/commit/4e36273fe750f72d2c6e1b34428bf350e894b873))
* **fabrication:** ask for the material instead of slicing as PLA ([c3a8250](https://github.com/mattjenks/cta-skills/commit/c3a8250ae917fa9c82a0c753fba2ee0b5a3016c0))
* **fabrication:** cap the ranges written to one file ([56d2221](https://github.com/mattjenks/cta-skills/commit/56d22210f7300aac5b455600b080037b156d7a8a))
* **fabrication:** number ranges by build position and give each slice its own home ([34d5b0a](https://github.com/mattjenks/cta-skills/commit/34d5b0a9c68e9ec03443556bb54497cbc0d819ad))
* **fabrication:** read a spaced fibre name as the fibre filament ([9c524cc](https://github.com/mattjenks/cta-skills/commit/9c524cc8dbd33ae7fff56081c53e8f51a6108faf))
* **fabrication:** refuse unclear fibre names and long range ids ([5c187f5](https://github.com/mattjenks/cta-skills/commit/5c187f5a334723584b1dcce4ad756cf392f7c688))

## [0.17.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.16.0...fabrication-v0.17.0) (2026-12-22)


### Features

* **fabrication:** check feature outlines before use ([189b9c1](https://github.com/mattjenks/cta-skills/commit/189b9c164009c965df11b889f0025acb8c3dbabc))
* **fabrication:** color a sculpt by feature outlines ([bd16f89](https://github.com/mattjenks/cta-skills/commit/bd16f89f72d29244d1a6b4fe3eaf402d175d7aae))
* **fabrication:** color features also from four high corner views ([e1a67b0](https://github.com/mattjenks/cta-skills/commit/e1a67b0c899fa22adcf96d36a238e09ef8f26bac))
* **fabrication:** color skill draws feature outlines (color features task 6) ([b436f76](https://github.com/mattjenks/cta-skills/commit/b436f76389ce7020068b00a87e1e51330e488928))
* **fabrication:** feature labeller and scorer (color features task 4) ([ccf7a62](https://github.com/mattjenks/cta-skills/commit/ccf7a62f4bffbb4cbe28229a6bcbeac0ab47b7c4))
* **fabrication:** feature views with recorded cameras ([094a525](https://github.com/mattjenks/cta-skills/commit/094a525e1a766997ae96340e0a3c74e2eae13b83))
* **fabrication:** paint features from outlines ([65ae7b8](https://github.com/mattjenks/cta-skills/commit/65ae7b88c6c2dd9af836e77cea5f5c5656f3d025))
* **fabrication:** painted renders and single-feature corrections (color features task 5) ([338e9d2](https://github.com/mattjenks/cta-skills/commit/338e9d2ccb02e4fa6cc76034315bc6c08d766ad5))


### Bug Fixes

* **fabrication:** a redraw keeps the views it leaves out (color features task 6 fix 2) ([cb7f735](https://github.com/mattjenks/cta-skills/commit/cb7f7351510b4b235e10d634b7ec1761584df0ce))
* **fabrication:** a redraw sees the painting and its earlier views (color features task 6 fix 2) ([8826244](https://github.com/mattjenks/cta-skills/commit/8826244da0be9be2438b89fcc046cec2989604f6))
* **fabrication:** base problems, route judgment and change example (color features task 6 fix 1) ([5907ce5](https://github.com/mattjenks/cta-skills/commit/5907ce5c8ece46c4c358cb43ef26d73865225a0d))
* **fabrication:** fill faces behind an outline and holes in a feature (color features task 4 fix 2) ([2f1c8d4](https://github.com/mattjenks/cta-skills/commit/2f1c8d48427a8aa61d3dfda5be608cda750fa0fd))
* **fabrication:** measure a hole against the whole features it touches (color features task 4 fix 3) ([f2a6505](https://github.com/mattjenks/cta-skills/commit/f2a650508e4ee03050863ebf80a94b4e2ff6f217))
* **fabrication:** say what follows a refused outline answer ([a101b11](https://github.com/mattjenks/cta-skills/commit/a101b11abf12ec5fb9f36940acba0e0012255157))
* **fabrication:** state the outline rules and the unheld-feature rule (color features task 4 fix 1) ([99ce997](https://github.com/mattjenks/cta-skills/commit/99ce997a181ef4d139238e65d08ab3bfb3076fae))
* **fabrication:** the outline answer is checked before the shell reads it ([01ea9e8](https://github.com/mattjenks/cta-skills/commit/01ea9e8c7e73a5c0157bcf558af3cbedf60a6e16))

## [0.16.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.15.0...fabrication-v0.16.0) (2026-12-21)


### Features

* **fabrication:** color regions for painted 3MF ([94c9aff](https://github.com/mattjenks/cta-skills/commit/94c9aff755c538be9b7a9c48ef57bd797d87b821))
* **fabrication:** color skill for painted 3MF ([1056937](https://github.com/mattjenks/cta-skills/commit/1056937ceb43ed675ff223fcc22aa7474fec0b37))
* **fabrication:** export a painted 3MF with slot read-back ([0d8702b](https://github.com/mattjenks/cta-skills/commit/0d8702baed86b01758b578f489d6ea4cfca75e93))
* **fabrication:** numbered region renders for labelling ([0790523](https://github.com/mattjenks/cta-skills/commit/07905235afd76daf20146e2ad305dde4ae841e78))
* **fabrication:** paint regions by label with border refinement ([a548bd0](https://github.com/mattjenks/cta-skills/commit/a548bd0dfbe8e2356be5117df9d773c5535e362d))
* **fabrication:** painted 3MF writer and slot read-back ([adaba2f](https://github.com/mattjenks/cta-skills/commit/adaba2f33f565b53404d21863a1f2b13e2ef1434))
* **fabrication:** repair keeps color and bodies as mesh attributes ([b2f23af](https://github.com/mattjenks/cta-skills/commit/b2f23af762dea8e755b698d1199c3533da37937f))
* **fabrication:** segment a mesh into color regions by body or color ([ad7d6b1](https://github.com/mattjenks/cta-skills/commit/ad7d6b1b911a52a5f5d44ab44c0a11ec216be953))
* **fabrication:** segment by shape and re-split one region ([ca31430](https://github.com/mattjenks/cta-skills/commit/ca314303589d00daeff7088b3abbbe23af2dd249))


### Bug Fixes

* **fabrication:** keep opus out of the color skill argument hint ([74ac624](https://github.com/mattjenks/cta-skills/commit/74ac624947613e08a8102287633305eee6c74057))
* **fabrication:** pass --colors to segment in the color skill ([3617998](https://github.com/mattjenks/cta-skills/commit/3617998f7bff54b536d1429b7013ef8bec810855))

## [0.15.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.14.0...fabrication-v0.15.0) (2026-12-20)


### Features

* **fabrication:** close-out waits on toy rules ([3b0c6d5](https://github.com/mattjenks/cta-skills/commit/3b0c6d50db51d8a0c6d53725b4d9591154e0e402))
* **fabrication:** skills ask the toy rules ([534ec6f](https://github.com/mattjenks/cta-skills/commit/534ec6fce9fac13b874c7d34a905ecc4d885726e))
* **fabrication:** toy check and record ([ada7a7b](https://github.com/mattjenks/cta-skills/commit/ada7a7b1fe7d6ac891b77bd3b7b7739583644d9a))
* **fabrication:** toy rule commands ([901364c](https://github.com/mattjenks/cta-skills/commit/901364ca4b7f82dd4a4abe341c1cfc7289d8b1b3))
* **fabrication:** toy rule tables and seed rules ([e16220f](https://github.com/mattjenks/cta-skills/commit/e16220f109c98ba7b2f19250cc52848d7ac52abb))
* **fabrication:** toy rules and a close-out gate ([df71486](https://github.com/mattjenks/cta-skills/commit/df71486fc9651934e671c9e951977a667feab73b))


### Bug Fixes

* **fabrication:** closeout step number and seeded slugs in the toy eval ([a1c9409](https://github.com/mattjenks/cta-skills/commit/a1c94090fb0dccc469e940270975ea12921c7849))
* **fabrication:** require and trim toy rule title, check text and source ([dc07576](https://github.com/mattjenks/cta-skills/commit/dc075763f6901a784f856d3d642389bed9189135))

## [0.14.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.13.0...fabrication-v0.14.0) (2026-12-19)


### Features

* **fabrication:** import skill for downloaded models ([1706e4d](https://github.com/mattjenks/cta-skills/commit/1706e4d8dbc93be09f5aa1f627cad873b899f6d6))
* **fabrication:** import skill for downloaded models ([5ed1ef1](https://github.com/mattjenks/cta-skills/commit/5ed1ef192b90e2be7c16abac1d80e0d419894cd5))


### Bug Fixes

* **fabrication:** check source_url and pass paths on stdin in import ([8eb8926](https://github.com/mattjenks/cta-skills/commit/8eb89264dd4cf921c3de43a4f48035cecb8f4ee9))
* **fabrication:** use a valid priority in the import brief example ([34d36e0](https://github.com/mattjenks/cta-skills/commit/34d36e0b3b34616cdde4ab22a173cdeffaa32dff))

## [0.13.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.12.0...fabrication-v0.13.0) (2026-12-19)


### Features

* **fabrication:** assembly setup, new, run and find ([66224bb](https://github.com/mattjenks/cta-skills/commit/66224bb69b71623063863b3d90e221f6c305acac))
* **fabrication:** assembly skill ([5845610](https://github.com/mattjenks/cta-skills/commit/5845610cf6438447c8c8da694d430ed47c4f472a))
* **fabrication:** migration 010 for assemblies and parameter facts ([7147802](https://github.com/mattjenks/cta-skills/commit/714780293df4f56d183b8f8abc1f79e61aa2f206))
* **fabrication:** parameter facts and the assembly condition ([61140a6](https://github.com/mattjenks/cta-skills/commit/61140a6d2ddd59f53b51f3436a447872961a6481))
* **fabrication:** record assemblies from a good print ([651235b](https://github.com/mattjenks/cta-skills/commit/651235b9c69236c7e55f39a68e61fe519c26c215))
* **fabrication:** reusable build123d assemblies ([14ec9d6](https://github.com/mattjenks/cta-skills/commit/14ec9d658450a414fb1330d86c2a1d016134bb6e))
* **fabrication:** sandboxed build123d runner ([9a5a0d0](https://github.com/mattjenks/cta-skills/commit/9a5a0d08edae54d054e28600671c628090c46623))


### Bug Fixes

* **fabrication:** assembly record needs --name and a fresh run ([76ac825](https://github.com/mattjenks/cta-skills/commit/76ac825897ca68e7d8663e4dbb29e52f48497e9b))
* **fabrication:** deny fork in the CAD sandbox and kill the group after a normal exit ([a1fbee0](https://github.com/mattjenks/cta-skills/commit/a1fbee01e43b40911e2a86f5e4289077ce41c99a))
* **fabrication:** keep only the tail of CAD runner output ([97806fd](https://github.com/mattjenks/cta-skills/commit/97806fd5b93f5d1d2f4dad5bbc89a957b17e4be6))
* **fabrication:** refuse a sandbox interpreter folder at root, home or above ([b41f454](https://github.com/mattjenks/cta-skills/commit/b41f454a8e15c1f4caf79240401e7c2770c042fa))

## [0.12.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.11.0...fabrication-v0.12.0) (2026-12-19)


### Features

* **fabrication:** evidence and promotion ([3b2ecb3](https://github.com/mattjenks/cta-skills/commit/3b2ecb38894e6f38e931829bb4516784506c8f7e))
* **fabrication:** fact and term commands ([4d5abb8](https://github.com/mattjenks/cta-skills/commit/4d5abb8c9b1efe81af3eab62dd737ff574442e5e))
* **fabrication:** group multi-row writes for undo (task 2) ([b106ac5](https://github.com/mattjenks/cta-skills/commit/b106ac5d7843b43542aff6229ce7ce14d6de101f))
* **fabrication:** match facts against a job context ([3e74c34](https://github.com/mattjenks/cta-skills/commit/3e74c34ee07a952f47e2bf38422283e6db0db1ff))
* **fabrication:** migrate presets and lessons to scoped facts ([83d9ecf](https://github.com/mattjenks/cta-skills/commit/83d9ecf134bd834b5ee6af797f34d21eca54ae6d))
* **fabrication:** open to send and sent-file check ([11f824b](https://github.com/mattjenks/cta-skills/commit/11f824b61f670241eb6b417aa70372c8814ff9bb))
* **fabrication:** scoped facts, job context and maturity ([c1dcd70](https://github.com/mattjenks/cta-skills/commit/c1dcd70ee1dc5ec49f6921b1d48c5929292a453c))
* **fabrication:** skills use scoped facts and job context ([d68e728](https://github.com/mattjenks/cta-skills/commit/d68e728b3d44397a9ca45da21bffe1f1ce2344be))
* **fabrication:** slice applies scoped facts ([35fbdcf](https://github.com/mattjenks/cta-skills/commit/35fbdcfcf016181d725f47788f7a5cdb2438de59))
* **fabrication:** techniques with conditions ([44309e8](https://github.com/mattjenks/cta-skills/commit/44309e89f717bf7bf1dc1745c25543a1f1897016))


### Bug Fixes

* **fabrication:** a general supports_on fact no longer beats a technique fact ([fd5e471](https://github.com/mattjenks/cta-skills/commit/fd5e47129e4beab3cfc302c0b26f94e14015a0c6))
* **fabrication:** carry maturity on send checklist fact items ([c239f55](https://github.com/mattjenks/cta-skills/commit/c239f5572a80516a87f8287556bfe61e5f0442d6))
* **fabrication:** fact update unverified alone, term label check ([c7fb2fa](https://github.com/mattjenks/cta-skills/commit/c7fb2fa2a11038701fbf5723779129148f3902a7))
* **fabrication:** job answer update_fact supersedes the old fact ([cf19655](https://github.com/mattjenks/cta-skills/commit/cf19655af94bafb741f7d381fe2d1d557d4f0d3a))
* **fabrication:** keep general facts under recall --filament and --material ([06d5da3](https://github.com/mattjenks/cta-skills/commit/06d5da32c91b40c314f91526d3c79a7049efde2e))
* **fabrication:** record job_technique rows when a job is opened ([01bd22e](https://github.com/mattjenks/cta-skills/commit/01bd22e9d9012c9ed81fd1236d2ee5a3d9808b62))
* **fabrication:** task 7 spec-check findings ([f74bfa6](https://github.com/mattjenks/cta-skills/commit/f74bfa6f2542581c36abd32379efc8c6f4a9990e))
* **fabrication:** task 9 spec-check findings ([ba6817a](https://github.com/mattjenks/cta-skills/commit/ba6817a31bf40f3eacf33e4f4ab59f164aa3b952))
* **fabrication:** treat a missing extruder as slot 1 ([99aa6c1](https://github.com/mattjenks/cta-skills/commit/99aa6c1f2b803926de63cdc2220c1ed173dcfad1))

## [0.11.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.10.0...fabrication-v0.11.0) (2026-12-17)


### Features

* **fabrication:** match and apply slice settings from preset rows ([8cda91e](https://github.com/mattjenks/cta-skills/commit/8cda91ec9623e85f2b391667dda3c03e6e287f63))
* **fabrication:** migration 008, preset conditions and seeded slice settings ([54de12c](https://github.com/mattjenks/cta-skills/commit/54de12ce7fbfb335e960b259e2eea41775fcbb79))
* **fabrication:** preset add takes conditions and checks the field ([3e3c747](https://github.com/mattjenks/cta-skills/commit/3e3c74739745239f4d4cabd049713335f5220801))
* **fabrication:** send checklist after slicing ([422da5a](https://github.com/mattjenks/cta-skills/commit/422da5a4cc881d9ce6f5b4831e0bd87b919b8ae3))
* **fabrication:** slice run applies database presets ([0146d97](https://github.com/mattjenks/cta-skills/commit/0146d97aeba69e550ca5f7a2d6883a1a16aef659))
* **fabrication:** slice settings come from the fab database ([caeddf9](https://github.com/mattjenks/cta-skills/commit/caeddf9ce7e5defb4d82c3071a9900efe62ec358))


### Bug Fixes

* **fabrication:** checklist uses the estimate check and the chosen plate ([f8a0c2a](https://github.com/mattjenks/cta-skills/commit/f8a0c2a40bd9b136207f08c3c2452fc2ddea6e9f))
* **fabrication:** do not warn about drift on a job row the owner overrode ([3648042](https://github.com/mattjenks/cta-skills/commit/3648042ea2add7c7da6ed1673902dba68234b5e7))
* **fabrication:** job numbers are ASCII, offsets never use exponents ([8e4f7e4](https://github.com/mattjenks/cta-skills/commit/8e4f7e4c42487e0e6a85d2214d7e85c72dd51e1a))
* **fabrication:** keep three decimals on factor rows and skip negative results ([f86ceb7](https://github.com/mattjenks/cta-skills/commit/f86ceb7589c1751bb8963d1b62c1be5604272919))
* **fabrication:** list outranked and replaced preset rows as skipped ([be00941](https://github.com/mattjenks/cta-skills/commit/be00941b7f8543ce3c9d0daece5ebda1a1472924))
* **fabrication:** preset add checks the relation pair before anything else ([24392b7](https://github.com/mattjenks/cta-skills/commit/24392b71b4e9c456ccee3a40753dc1d03906b8f9))
* **fabrication:** preset rows override designer settings by default ([c55b99d](https://github.com/mattjenks/cta-skills/commit/c55b99dc2e0e28548478dbfc7dc95ecc47d3563c))
* **fabrication:** seed notes keep the old slice-rules reasons ([1d8c442](https://github.com/mattjenks/cta-skills/commit/1d8c442651d19a33a67db384ff9c55f4aae0b618))
* **fabrication:** skills name no printer-choice limits ([ee8ecd6](https://github.com/mattjenks/cta-skills/commit/ee8ecd600b1b7caba24cd57a976a016acbd942eb))

## [0.10.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.9.0...fabrication-v0.10.0) (2026-12-13)


### Features

* **fabrication:** a design holds many source links ([79df39c](https://github.com/mattjenks/cta-skills/commit/79df39c22941ada7028a4a57fd5d777973569727))
* **fabrication:** design_link table ([69fa5c9](https://github.com/mattjenks/cta-skills/commit/69fa5c97e49dde50489190150c32d4c4fbb5bdff))
* **fabrication:** task 2, design link add, list and remove ([652d586](https://github.com/mattjenks/cta-skills/commit/652d586b668fdb078d510b9c9e6516b4e865a181))


### Bug Fixes

* **fabrication:** refuse control, format and line-separator characters in link labels and urls ([4cca94b](https://github.com/mattjenks/cta-skills/commit/4cca94bc4f7f1c7d57b4731f63dcdc10aa4307d7))
* **fabrication:** store an empty link label as NULL ([fe9bfc4](https://github.com/mattjenks/cta-skills/commit/fe9bfc41e9516b3b344c4afa2abcd4cd4b5a03ad))

## [0.9.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.8.0...fabrication-v0.9.0) (2026-12-13)


### Features

* **fabrication:** back up fab.db after every write ([212febc](https://github.com/mattjenks/cta-skills/commit/212febc7378dead4e2346b5699f8ba0b9d2a98b7))
* **fabrication:** design notes field and design update --clear (F76) ([6566eba](https://github.com/mattjenks/cta-skills/commit/6566eba62ba67ff33230172e778296a90fbe1b4f))
* **fabrication:** feedback command for other plugins ([2e6ed5c](https://github.com/mattjenks/cta-skills/commit/2e6ed5cb56d5a2fc43e476feddb410002c5c0347))
* **fabrication:** operations in fab.db, KB is R&D; backup after every write ([ca1c755](https://github.com/mattjenks/cta-skills/commit/ca1c755155dcc4d8e6ab503b10b150f873379529))
* **fabrication:** operations records live only in the database; retire migrate ([e38d9fc](https://github.com/mattjenks/cta-skills/commit/e38d9fc5d6669b1be595033d6e105870897f318c))
* **fabrication:** recall answers other plugins as a collector ([303a327](https://github.com/mattjenks/cta-skills/commit/303a327bd2cd192886764febd38a217a82928a3a))
* **fabrication:** record a design's designer ([0c99373](https://github.com/mattjenks/cta-skills/commit/0c99373dd5082786ba4888dd1da92cf33976aa4b))
* **fabrication:** the gallery takes final photos only ([e77709b](https://github.com/mattjenks/cta-skills/commit/e77709bd3ac8fcf486558beae827bdc8a1e50d4b))


### Bug Fixes

* **fabrication:** a malformed backup path never fails a committed write ([ed2cc40](https://github.com/mattjenks/cta-skills/commit/ed2cc405299161d3d8e0700288803597db586c0e))
* **fabrication:** design update --clear works for intent fields ([ca9ac06](https://github.com/mattjenks/cta-skills/commit/ca9ac06aafb4e0a35564d32403a401701d7c71e1))
* **fabrication:** generate echoes the backup line too ([697481c](https://github.com/mattjenks/cta-skills/commit/697481c25d66cffc2d886a53b6e2c05d3ae64096))
* **fabrication:** per-write backup copies are mode 600 ([d4ed5b9](https://github.com/mattjenks/cta-skills/commit/d4ed5b957cb95240e04e363e53e9929d53723e8f))

## [0.8.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.7.1...fabrication-v0.8.0) (2026-12-12)


### Features

* **fabrication:** closeout links jobs and photos and closes with incomplete history ([48774ce](https://github.com/mattjenks/cta-skills/commit/48774ce5298977c239b14b795b46d92b3d605372))
* **fabrication:** closeout links jobs and photos, closes with incomplete history, defaults answers ([f86a118](https://github.com/mattjenks/cta-skills/commit/f86a1182db0fa6b205198c827c3bdfe2c02810d2))
* **fabrication:** image prep for lithophanes in headless Blender (task 4) ([8826304](https://github.com/mattjenks/cta-skills/commit/88263043232105771c89136dbc4ecdf636a79c15))
* **fabrication:** light sockets, image prep and brim contact in the skills ([242fe51](https://github.com/mattjenks/cta-skills/commit/242fe51898e6e775a4205f57df64944e7aa3f2e8))
* **fabrication:** light source records with listed or measured facts ([06200b7](https://github.com/mattjenks/cta-skills/commit/06200b748b654b114874889e28b16e35ed186ee0))
* **fabrication:** light_source table with the Yizhet seed ([8cf4346](https://github.com/mattjenks/cta-skills/commit/8cf43469346d7d661592b73239344d30b43d50e3))
* **fabrication:** lithophane rules for any shape, learned by test ([29f22b9](https://github.com/mattjenks/cta-skills/commit/29f22b92bca95ee7c532c28dc8f509d95a4ce995))
* **fabrication:** lithophanes of any shape, light sources and image prep ([09c4c19](https://github.com/mattjenks/cta-skills/commit/09c4c197d6053ba5d1cb9a1f8ced240f56af3765))
* **fabrication:** validate plate contact through a brim ([8314d26](https://github.com/mattjenks/cta-skills/commit/8314d26398ba7519d07bdd3638d291d04e1e04f8))


### Bug Fixes

* **fabrication:** brim in refine validate, no bore number, placeholders and ranges ([0f94565](https://github.com/mattjenks/cta-skills/commit/0f94565e799e619a1267f6a3c4c036178563ffb2))
* **fabrication:** closeout record takes one answer, finders reject unsafe values ([64f2f9d](https://github.com/mattjenks/cta-skills/commit/64f2f9d7dabf42ea68c78cc780ea7790c701edd9))
* **fabrication:** lithophane questions for view, filament, mesh and image values; allow light show ([56ac05b](https://github.com/mattjenks/cta-skills/commit/56ac05b567ad5f76daab1c299abbdbb6143b95f2))
* **fabrication:** turn phone photos upright in image prep ([e886e96](https://github.com/mattjenks/cta-skills/commit/e886e96bed83132681b0d8ce0c10fb8e590e4ddf))
* **fabrication:** turn phone photos upright in image prep ([513f855](https://github.com/mattjenks/cta-skills/commit/513f855a06b7f23cafa897090ff8adb572a70967))

## [0.7.1](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.7.0...fabrication-v0.7.1) (2026-12-11)


### Bug Fixes

* **fabrication:** keep the designer's brim and decorative infill ([4a68f30](https://github.com/mattjenks/cta-skills/commit/4a68f30fe0e2acba2c93455bc647bae4ea911fd8))
* **fabrication:** keep the designer's brim and decorative infill ([bfb4c6f](https://github.com/mattjenks/cta-skills/commit/bfb4c6f3b887df6e0185ea0d26ed79586fc25bd0))

## [0.7.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.6.1...fabrication-v0.7.0) (2026-12-11)


### Features

* **fabrication:** design intent and command-line slicing ([017b77b](https://github.com/mattjenks/cta-skills/commit/017b77bbe182956b2f17412078f48a5a2e49f1b5))
* **fabrication:** design intent fields and slice table ([e9cc283](https://github.com/mattjenks/cta-skills/commit/e9cc283a0d4ddeb0a2546e48b5a980f57d6c9a14))
* **fabrication:** fab.py slice commands ([5353870](https://github.com/mattjenks/cta-skills/commit/5353870116d30ad54a67f26fcbac2795f2989dc4))
* **fabrication:** slice checks, AMS match and printer choice ([8f64e8e](https://github.com/mattjenks/cta-skills/commit/8f64e8ea1d2106fbdcad077ec2533c18473869c3))
* **fabrication:** slice skill and intent at start ([1a79d8f](https://github.com/mattjenks/cta-skills/commit/1a79d8f0c64b9d884ff5b1b07533867ed7d99f4d))
* **fabrication:** slicer presets, retarget and intent rules ([001ed54](https://github.com/mattjenks/cta-skills/commit/001ed54076a62324bbe2c7a4e52ebfaa60506d10))
* **fabrication:** slicer runner, result parsing and height ranges ([453d781](https://github.com/mattjenks/cta-skills/commit/453d7812a1585de0fd05816b2fb1a7c6ded98cb9))


### Bug Fixes

* **fabrication:** add the start intent eval and align the grader ([d8333d6](https://github.com/mattjenks/cta-skills/commit/d8333d6d019cc2831fa81f4dd1589db0adfc394b))
* **fabrication:** allow the plate gcode_file path Bambu Studio writes ([fb0b759](https://github.com/mattjenks/cta-skills/commit/fb0b7595b90c5f7e2705e0154d555406dec2dc75))
* **fabrication:** apply speed rule and overrides to list-valued settings ([e1ddb84](https://github.com/mattjenks/cta-skills/commit/e1ddb845e16f2e359462896f1ca0f25c3556d950))
* **fabrication:** check a project's bed type against the fixed list ([a472a79](https://github.com/mattjenks/cta-skills/commit/a472a79e197e519dd619305ac0f4b95cb0c27d9b))
* **fabrication:** choose the printer with the part's size ([6324945](https://github.com/mattjenks/cta-skills/commit/632494508a5998ac999e13474339a560fa74fb26))
* **fabrication:** clean dropped and kept setting names and values ([0ccd6bf](https://github.com/mattjenks/cta-skills/commit/0ccd6bf035dcd73ef8640d8844334ebed0995271))
* **fabrication:** drop the assistant name from a code comment ([a906bb7](https://github.com/mattjenks/cta-skills/commit/a906bb78b204e962ee00ca0fb9682faf7aea8e0d))
* **fabrication:** fall back to the default process when the project's is not a preset ([3ff8a2e](https://github.com/mattjenks/cta-skills/commit/3ff8a2e299d4cb5bb9857aef7386af42bea6abdf))
* **fabrication:** keep one element when a list setting is empty ([282c11a](https://github.com/mattjenks/cta-skills/commit/282c11a22236c4e67a43de345ea3f7df50337d99))
* **fabrication:** pass the bed to the slicer and add a brim the preset lacks ([3d0e261](https://github.com/mattjenks/cta-skills/commit/3d0e261b1bddae7a69ccd6df047e5281057bd3bd))
* **fabrication:** read 3MF metadata ignoring namespaces and name case ([585e60f](https://github.com/mattjenks/cta-skills/commit/585e60fc4cae229cb73843b130f876b07ba1e63c))
* **fabrication:** say when existing height ranges are replaced ([ba691ef](https://github.com/mattjenks/cta-skills/commit/ba691ef9dc6fd4b059e4aebbe2f2aab910b12bf2))
* **fabrication:** slice CLI spec check round 1 ([1841434](https://github.com/mattjenks/cta-skills/commit/1841434c18dc1a84b41fca090085a620f5ed07c9))
* **fabrication:** slice reference says a slicer failure exits 2 ([803aa19](https://github.com/mattjenks/cta-skills/commit/803aa190694bc332ea6c09b6b6ff0795bea42956))
* **fabrication:** treat gcode flags and enums as values, not G-code text ([c99ce7e](https://github.com/mattjenks/cta-skills/commit/c99ce7e3da46b3a6a55a6440a35953325fea91ea))

## [0.6.1](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.6.0...fabrication-v0.6.1) (2026-12-11)


### Bug Fixes

* **fabrication:** 1-based AMS zone slots and a 15 s printer listen window ([e0db051](https://github.com/mattjenks/cta-skills/commit/e0db051b818b94e91816c8fc0d03ac03101fb3c8))
* **fabrication:** 1-based AMS zone slots and a 15 s printer listen window ([11aa6a3](https://github.com/mattjenks/cta-skills/commit/11aa6a37e45e7d79bc6ad6162e03ad04fd7bc62a))

## [0.6.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.5.0...fabrication-v0.6.0) (2026-12-10)


### Features

* **fabrication:** parse printer status, AMS and nozzles ([0e9ad6d](https://github.com/mattjenks/cta-skills/commit/0e9ad6d1f49cf37ee46de42453c190e7d451e30c))
* **fabrication:** printer setup commands and capability profiles ([219324b](https://github.com/mattjenks/cta-skills/commit/219324b05fdff7e4a1c21b2b92373711de14c4b5))
* **fabrication:** printer skill and README ([aa6fdf9](https://github.com/mattjenks/cta-skills/commit/aa6fdf9f55294d3e60c9bab18d92d7972ece8921))
* **fabrication:** read-only printer client with pinned TLS ([af56cb0](https://github.com/mattjenks/cta-skills/commit/af56cb0a176aea91e23aa1299f3d5f4fb45a45a7))
* **fabrication:** read-only printer MCP server; guard blocks its key ([ea354f9](https://github.com/mattjenks/cta-skills/commit/ea354f96a61b5eabeb0320af9bf57dbaa3a5126a))
* **fabrication:** read-only printer status, AMS and nozzle for the P2S and H3C ([39245d7](https://github.com/mattjenks/cta-skills/commit/39245d7bfb8098b8f730738477097d5b67ad15c8))


### Bug Fixes

* **fabrication:** take name_ok from the raw DevName before cleaning ([f189e3e](https://github.com/mattjenks/cta-skills/commit/f189e3eb285636e8e0a97730e4ad6760943e9f76))

## [0.5.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.4.0...fabrication-v0.5.0) (2026-12-10)


### Features

* **fabrication:** generate concept images and meshes with Meshy, gated by owner approval ([da19cd9](https://github.com/mattjenks/cta-skills/commit/da19cd929b52c03e2bfd6efd2b2c4b2e41ee5041))
* **fabrication:** generate quote, budget and ledger commands ([be22b6b](https://github.com/mattjenks/cta-skills/commit/be22b6bbe13920636f11e3873d7d948552ad4381))
* **fabrication:** generate skill for Meshy images and meshes ([1b80dc5](https://github.com/mattjenks/cta-skills/commit/1b80dc5598b53e9bfd645fb38d5a1b37d01c56df))
* **fabrication:** generation ledger, pricing and quote checks ([84386bb](https://github.com/mattjenks/cta-skills/commit/84386bbf2bb846d041b71d48d4078753d5410c6d))
* **fabrication:** meshy approval, spend gate and task hooks ([95ae572](https://github.com/mattjenks/cta-skills/commit/95ae572b5d57514ad42e468df2937eeae9bea2cd))
* **fabrication:** Meshy server launcher with Keychain key and pinned version ([5c8af35](https://github.com/mattjenks/cta-skills/commit/5c8af359c51bcc7479c9ba7cbea4e0fc19e7fa58))


### Bug Fixes

* **fabrication:** finished quotes cannot flip status; rename cancel test; README says budgets cover images only ([2381bc4](https://github.com/mattjenks/cta-skills/commit/2381bc4acb137e6e6746cb28a0fe59543db2d106))
* **fabrication:** gate measures the 60-minute window from the approve line and refuses replays ([ab65932](https://github.com/mattjenks/cta-skills/commit/ab65932ae76d75494915d0fee0a5179c581e70ff))
* **fabrication:** gate refuses mesh tools and closed budgets on a budget-drawn row ([2745f43](https://github.com/mattjenks/cta-skills/commit/2745f431e0338058326db578592db5ee2e9aa737))
* **fabrication:** gate refuses when the transcript cannot be read for the replay check ([3125912](https://github.com/mattjenks/cta-skills/commit/3125912354789812317d6857462aaf6bbf855f8e))
* **fabrication:** Meshy server runs with HOME set to its own folder ([d0bd213](https://github.com/mattjenks/cta-skills/commit/d0bd213890650169c7d9ace8ec036f44ebb8caed))
* **fabrication:** task 1 pricing per server docs (4k texture, meshy-6/7.1, texture_model) ([cc82aa2](https://github.com/mattjenks/cta-skills/commit/cc82aa230dbe427eb03946366802d0adcb6ca40f))

## [0.4.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.3.1...fabrication-v0.4.0) (2026-12-09)


### Features

* **fabrication:** Blender ops for repair, size, base, recess, preview, export and coupon ([21a9adb](https://github.com/mattjenks/cta-skills/commit/21a9adb15982c6c8bee367d086b0c2f1fe242f3c))
* **fabrication:** Blender prep, refine and validate skills ([34e2fbb](https://github.com/mattjenks/cta-skills/commit/34e2fbbaf829c971a75566119332ac3292df16d3))
* **fabrication:** fit writes the coupon file; README rows ([63e8d09](https://github.com/mattjenks/cta-skills/commit/63e8d092cbdee41ddf6c6aa55dba256e9785093c))
* **fabrication:** headless Blender runner and blender command ([03917bf](https://github.com/mattjenks/cta-skills/commit/03917bf26f42bdc5121f2528122a08926e0daacb))
* **fabrication:** refine skill ([888200b](https://github.com/mattjenks/cta-skills/commit/888200bc2d386d9d9eec0bef8bc93eed3fcec7a8))
* **fabrication:** STL reader and printability checks ([d7839f2](https://github.com/mattjenks/cta-skills/commit/d7839f2e3f0bf25e16cf19a435a41f6af31f1438))
* **fabrication:** validate command and skill ([8088371](https://github.com/mattjenks/cta-skills/commit/808837161aef259f60cc5ed390520aec151fccea))


### Bug Fixes

* **fabrication:** check .mtl texture paths stay inside the input folder ([7fa527d](https://github.com/mattjenks/cta-skills/commit/7fa527d20eb73e945121c917b46d76b9b03e0a90))
* **fabrication:** fit coupon eval case is one YAML document ([6d41e7f](https://github.com/mattjenks/cta-skills/commit/6d41e7ff912420424856ea28398641bec99bccc9))
* **fabrication:** mtl number check no longer shadowed by validate's helper ([5bf9677](https://github.com/mattjenks/cta-skills/commit/5bf96772e66b68030fb80d55a61cacfddb375e98))
* **fabrication:** mtl texture check covers spaced paths and oversized files ([cef2d3a](https://github.com/mattjenks/cta-skills/commit/cef2d3ab72cdb4525db1edd1cd1ec06e5e17e49a))
* **fabrication:** never copy a downloaded .blend into the workspace ([44178a8](https://github.com/mattjenks/cta-skills/commit/44178a8b20c3351a49dda3477885561fc9351cdb))
* **fabrication:** no .blend1 backups beside saved blends ([88bd9d7](https://github.com/mattjenks/cta-skills/commit/88bd9d7560e02b7452a80cd32f2876b081762f06))
* **fabrication:** README, validate report and refine revision wording ([085f3aa](https://github.com/mattjenks/cta-skills/commit/085f3aa54844ed37066fb2dc50d6dc5e4e6c9d4d))
* **fabrication:** real-Blender tests for recess refusals and coupon size ([e8a3171](https://github.com/mattjenks/cta-skills/commit/e8a31718e5c7474cc2e5e1fdb8e0c1b85d4fc618))
* **fabrication:** refine analyzes the exported STL before validate ([7c87995](https://github.com/mattjenks/cta-skills/commit/7c87995cf78e320870089af836bd2c44128783cc))
* **fabrication:** report the op's own reason when Blender exits nonzero ([36258dc](https://github.com/mattjenks/cta-skills/commit/36258dc7911c0e01f902c1efbe2243dfcf8677ea))

## [0.3.1](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.3.0...fabrication-v0.3.1) (2026-12-08)


### Bug Fixes

* **fabrication:** design ID and extension checks reject a trailing newline ([6da9840](https://github.com/mattjenks/cta-skills/commit/6da9840e4e41491eaa71091842c1f7f680bb0cb3))
* **fabrication:** design ID and extension checks reject a trailing newline ([23cce7c](https://github.com/mattjenks/cta-skills/commit/23cce7cf4153c0937b5a969a5a001cce405128cc))

## [0.3.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.2.0...fabrication-v0.3.0) (2026-12-08)


### Features

* **fabrication:** calibrate skill (task 8) ([61b9c38](https://github.com/mattjenks/cta-skills/commit/61b9c38603fb58009345ab002df7ae1b0aa5a128))
* **fabrication:** capture registers produced files, process-skill test scaffold ([4081465](https://github.com/mattjenks/cta-skills/commit/4081465338b1c0281bdab11a23ac409c890edeaf))
* **fabrication:** concept skill with per-kind critique rules ([e1db363](https://github.com/mattjenks/cta-skills/commit/e1db3631f2fe55c7b6cd0022e86db9452bdfad07))
* **fabrication:** fit skill, README skills table ([263d506](https://github.com/mattjenks/cta-skills/commit/263d506db936fcf92085e563c6771885496a28d3))
* **fabrication:** prep skill with per-kind pre-print checklists ([fbd78c6](https://github.com/mattjenks/cta-skills/commit/fbd78c6c581f6e2c989551128cbeb319afc29068))
* **fabrication:** process skills for concept, prep, remix, slicing, troubleshooting, calibration and fit ([f5ca3a8](https://github.com/mattjenks/cta-skills/commit/f5ca3a82fa733e09d535cd038ab9cd698c123f7e))
* **fabrication:** remix skill following the remix playbook ([06266b2](https://github.com/mattjenks/cta-skills/commit/06266b2ca34c55b7a1c0fb0f7ee167a7e203c3e3))
* **fabrication:** slice-review skill ([5afc7b8](https://github.com/mattjenks/cta-skills/commit/5afc7b88744f578814068337545a5cd421e9c1d9))
* **fabrication:** troubleshoot skill (task 7) ([6b74e25](https://github.com/mattjenks/cta-skills/commit/6b74e25b5f291886436c645e946de299843fd22b))
* **fabrication:** workspace command for report folders and next free names ([bc4572d](https://github.com/mattjenks/cta-skills/commit/bc4572ddb0a805fb9c980dd9566d142d78f4e541))


### Bug Fixes

* **fabrication:** remix checks 3MF entry names before the unzip line ([4d93584](https://github.com/mattjenks/cta-skills/commit/4d93584e6ea8c297b1fa3d2534159633cbc14281))
* **fabrication:** remix grader allows unzip reads, troubleshoot recall, capture stdin example ([d6dbc9a](https://github.com/mattjenks/cta-skills/commit/d6dbc9af686de503bb2747dcd1cf66299ad54576))
* **fabrication:** restore build README row, clarify fit clearance source ([6ecdc1b](https://github.com/mattjenks/cta-skills/commit/6ecdc1b1b40235f06b6e612ba11afe6947964d23))
* **fabrication:** slice-review checks mark unconfirmed paths ([9634a79](https://github.com/mattjenks/cta-skills/commit/9634a79918a1a74020c43e551a0cc7430d011972))

## [0.2.0](https://github.com/mattjenks/cta-skills/compare/fabrication-v0.1.0...fabrication-v0.2.0) (2026-12-08)


### Features

* **fabrication:** Apple Photos ideas import, selection and gallery export ([26639f6](https://github.com/mattjenks/cta-skills/commit/26639f6daf59e6b3fc3c8713697dd95c807fd725))
* **fabrication:** closeout check, record and close ([fdf5274](https://github.com/mattjenks/cta-skills/commit/fdf5274485688e95ba053fbfe952a1943ec11c90))
* **fabrication:** design, asset and job commands ([c1950d3](https://github.com/mattjenks/cta-skills/commit/c1950d3c9ab9651b49d80f1f3461ecbc54d8536c))
* **fabrication:** fab.db schema, paths and undo ([08dc3b3](https://github.com/mattjenks/cta-skills/commit/08dc3b36e9b377715aa09291eecd7a1fce9b1c59))
* **fabrication:** ideas, closeout and migrate skills ([a0efeaa](https://github.com/mattjenks/cta-skills/commit/a0efeaa2973d60fad20fc2a9b850965c4a7623a8))
* **fabrication:** lessons, issues, experiments, presets and recall ([8095af9](https://github.com/mattjenks/cta-skills/commit/8095af9e2c6b9b621e87137bcff56b1c45deb251))
* **fabrication:** records and close-out plugin ([a530e53](https://github.com/mattjenks/cta-skills/commit/a530e53a1a34d0895f302707bdbfb08dc3531cd8))
* **fabrication:** scaffold plugin and register it ([edd17d2](https://github.com/mattjenks/cta-skills/commit/edd17d2791fbc6e90311b322a372ab457812c19b))
* **fabrication:** start, capture and recall skills ([93537e5](https://github.com/mattjenks/cta-skills/commit/93537e5ef088a4a1f81d05facd8605f64a16e879))


### Bug Fixes

* **fabrication:** closeout dropped-design test, record via stdin-json ([c48c171](https://github.com/mattjenks/cta-skills/commit/c48c171f594c685c15f6bfc5ef79301cfbd2e3c0))
* **fabrication:** continue past a failed photo export, stop on a permission denial ([e476d33](https://github.com/mattjenks/cta-skills/commit/e476d3314eb119abadbb38bbd2a888b83ec6b8b5))
* **fabrication:** correct --unverified and job-label guidance in skills ([f076028](https://github.com/mattjenks/cta-skills/commit/f0760287a79caf037732dc81b056a4121345c8e8))
* **fabrication:** keep rejected asset paths from writing, JSON parse errors ([00dfdbc](https://github.com/mattjenks/cta-skills/commit/00dfdbc26898d602ac5a1a342dfe900672a48550))
* **fabrication:** keep the imported id when gallery keyword or caption sets fail ([da09c1d](https://github.com/mattjenks/cta-skills/commit/da09c1d8770566ffaf777818700eb435b0209eee))
* **fabrication:** migrate columns per table and dedupe, closeout and ideas wording ([427706f](https://github.com/mattjenks/cta-skills/commit/427706f62600941d4d664a0c9c3957e5de787e59))
* **fabrication:** migrate dedupe keeps never-migrated facts from touched sections ([8986acb](https://github.com/mattjenks/cta-skills/commit/8986acbecbe728930366cc6f14697ddcd8ad1a08))
* **fabrication:** row count guard, per-file gallery import, strict photo ids ([e918c66](https://github.com/mattjenks/cta-skills/commit/e918c6699ef7f2af71f88f21bdbaa95d8cb8b3ed))
* **fabrication:** strict unverified flag, null empty refs, supersede cycles ([28d670f](https://github.com/mattjenks/cta-skills/commit/28d670ffc5882811f06259a25c38e577929d3d83))
* **fabrication:** verify asset job labels and require strict booleans in stdin json ([6e5d9ff](https://github.com/mattjenks/cta-skills/commit/6e5d9ffcb258eba12b4fd6c8161e1d2732550242))

## 0.1.0 — records and close-out

- Plugin scaffold: the fabrication plugin, its tests and its registration in the marketplace.
