# Changelog

## [1.4.0](https://github.com/mattjenks/cta-skills/compare/learn-v1.3.0...learn-v1.4.0) (2026-12-31)


### Features

* **orders:** track 3D print orders, with final files, zipped backups and masked telemetry ([cbc5ae8](https://github.com/mattjenks/cta-skills/commit/cbc5ae8240f0539feccd6f812becb06b61bd5560))
* **telemetry:** zip every backup and keep 7 days ([e70cfe5](https://github.com/mattjenks/cta-skills/commit/e70cfe5ba6ffd1aa4d488b9cc9703d66b95bd710))

## [1.3.0](https://github.com/mattjenks/cta-skills/compare/learn-v1.2.0...learn-v1.3.0) (2026-12-25)


### Features

* **build:** run the full suite once per build and cut repeat reviews ([be16b0a](https://github.com/mattjenks/cta-skills/commit/be16b0a3038285a32064f2f124a0470c8c59c436))

## [1.2.0](https://github.com/mattjenks/cta-skills/compare/learn-v1.1.0...learn-v1.2.0) (2026-12-13)


### Features

* **fabrication:** operations in fab.db, KB is R&D; backup after every write ([ca1c755](https://github.com/mattjenks/cta-skills/commit/ca1c755155dcc4d8e6ab503b10b150f873379529))
* **learn:** fabrication feedback in the weekly report ([95c218f](https://github.com/mattjenks/cta-skills/commit/95c218fedea44367c8ccbe3067eefd7e6f348c11))
* **learn:** kb-audit flags operations records as misfiled ([6f143c8](https://github.com/mattjenks/cta-skills/commit/6f143c8b1720728738978a8bcb9990055db29649))
* **learn:** rules-drift flags rules that file operations data in the KB ([70fa49f](https://github.com/mattjenks/cta-skills/commit/70fa49f3ae569e8bf830923d00de8cd25b081b59))


### Bug Fixes

* **learn:** misfiled findings get their own fingerprint ([685bc8f](https://github.com/mattjenks/cta-skills/commit/685bc8f5d82a3eab6329dc5189a837ae528be2fc))
* **learn:** misfiled KB findings reach the weekly report ([32abe6f](https://github.com/mattjenks/cta-skills/commit/32abe6f88be71ce1f59b544b63d99ac915a6f9f8))
* **learn:** report skill picks --since before the report date and shows --fabrication as optional ([ae34567](https://github.com/mattjenks/cta-skills/commit/ae345671d70ea6a251bd57096ff8d94a9e8ba64b))

## [1.1.0](https://github.com/mattjenks/cta-skills/compare/learn-v1.0.0...learn-v1.1.0) (2026-12-04)


### Features

* digest and weekly report subjects are a name and a date; tidy matches both formats ([38d2e37](https://github.com/mattjenks/cta-skills/commit/38d2e37b6912f02a18624a5367215de56865695e))
* **monitor:** tidy step trashes older digests and weekly reports; plain subjects ([0206115](https://github.com/mattjenks/cta-skills/commit/02061158853788557b038e5ab69084b4587aebe7))

## [1.0.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.9.1...learn-v1.0.0) (2026-12-03)


### ⚠ BREAKING CHANGES

* **learn:** the weekly task moves to monitor; run /monitor:schedule after updating.

### Features

* **learn:** report collect prints a cta.learn.report object ([6a17a1b](https://github.com/mattjenks/cta-skills/commit/6a17a1b35a9a5c3a3d87f4d27475b66c1be85054))
* **learn:** retire learn:schedule and learn:deliver; report runs as a collector ([5c66724](https://github.com/mattjenks/cta-skills/commit/5c66724e2cd8d1b5665a9e962bcd1fb1846e370c))
* **learn:** run errors read the shared delivery log ([44b5357](https://github.com/mattjenks/cta-skills/commit/44b5357cbd759355baaa6954fa3e6f89dde0f8fe))


### Bug Fixes

* **learn:** report's finish applies outside collector mode only ([85fb9b9](https://github.com/mattjenks/cta-skills/commit/85fb9b9b3fc88b5b855a0f0e88acb3c76234696b))

## [0.9.1](https://github.com/mattjenks/cta-skills/compare/learn-v0.9.0...learn-v0.9.1) (2026-12-02)


### Bug Fixes

* **build:** commit gate reports common document and media files at info ([ff4c229](https://github.com/mattjenks/cta-skills/commit/ff4c2296927f8d58ecb2018e00f580be9ccd9e9e))

## [0.9.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.8.0...learn-v0.9.0) (2026-12-02)


### Features

* **learn:** distinct local file names verdicts.jsonl and overflow.md (F61) ([f781f4f](https://github.com/mattjenks/cta-skills/commit/f781f4fffeeb64c842bfcd88be097d986cc36913))
* **learn:** distinct names for learn's local files (stage 4, chunk 4) ([8c12265](https://github.com/mattjenks/cta-skills/commit/8c122651502055f13e832830bf2194f88c9140d9))


### Bug Fixes

* **learn:** audits move an unrenamed decision log before reading dismissals ([26f64fa](https://github.com/mattjenks/cta-skills/commit/26f64fa238ed9d3c197e7fb780cab915378f9296))

## [0.8.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.7.0...learn-v0.8.0) (2026-12-01)


### Features

* **build:** retro runs only on request and never asks for a rating ([3492bad](https://github.com/mattjenks/cta-skills/commit/3492bad1df8e0eea83e08e7f735c2853a2912e62))

## [0.7.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.6.0...learn-v0.7.0) (2026-12-01)


### Features

* **learn:** ablate, measure whether always-loaded rules earn their place ([0b406ed](https://github.com/mattjenks/cta-skills/commit/0b406ed945f79fa2289c18f2abe44b25c4b7ff86))


### Bug Fixes

* **learn:** ablate git failures after the nonce exit 2 without a traceback (R2-1) ([dabef32](https://github.com/mattjenks/cta-skills/commit/dabef329e8188d4752a0f4e891aa41e4d46b72da))
* **learn:** ablate grades only the layer HEAD holds (M3) ([6f20cb8](https://github.com/mattjenks/cta-skills/commit/6f20cb84cb8211c61c10531c52e9fe1bf18c3c0c))
* **learn:** ablate refuses an ancestor .claude/CLAUDE.md (L1) ([fd403f8](https://github.com/mattjenks/cta-skills/commit/fd403f883ea6545f6fec209ac1969beb20ad43ef))
* **learn:** ablate refuses git older than 2.40 (R2-2) ([633098e](https://github.com/mattjenks/cta-skills/commit/633098eea297bd6164a84b5241ba6f469da9674a))
* **learn:** ablate run notes carry no git stderr (L2) ([bd589fe](https://github.com/mattjenks/cta-skills/commit/bd589fed74c64772c17342b44e3ac932bbc4f9f0))
* **learn:** ablate skill runs the approved command in the background (M2) ([c63cefb](https://github.com/mattjenks/cta-skills/commit/c63cefbf7dc81bd320d17aea27a059db4fe62ced))
* **learn:** an ablate approval nonce is single use (M1) ([5b826f7](https://github.com/mattjenks/cta-skills/commit/5b826f794c51f655184b2019e295c0bc27c12ebc))
* **learn:** blind rules.md keeps rule text whole (L3) ([5be3adf](https://github.com/mattjenks/cta-skills/commit/5be3adf5942c3e0f35d20940f2eada97866a4168))
* **learn:** pin git inside the ablate child session (H1) ([a77e90a](https://github.com/mattjenks/cta-skills/commit/a77e90a8370c8f4547349ce75c4783c07f3be833))
* **learn:** post-run ablate git reads attributes from the base commit (L4) ([b579626](https://github.com/mattjenks/cta-skills/commit/b579626eb67ffdd5da60af62717c9e9a6c78ea9f))

## [0.6.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.5.0...learn-v0.6.0) (2026-12-01)


### Features

* **learn:** diagnose-session, cited diagnosis of one session ([feebb6a](https://github.com/mattjenks/cta-skills/commit/feebb6a75522c83f5154b94db366c93d80c27571))


### Bug Fixes

* **learn:** cap JSON nesting depth explicitly in diagnose ([d3ee685](https://github.com/mattjenks/cta-skills/commit/d3ee6855ad460f701c0721e7f44cf13fcc8daf0b))

## [0.5.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.4.0...learn-v0.5.0) (2026-12-01)


### Features

* **learn:** config for the kb audit scope ([4bc64b8](https://github.com/mattjenks/cta-skills/commit/4bc64b84de176315352c1cff599f05a21d0dbe81))
* **learn:** kb audit ledger ([8328271](https://github.com/mattjenks/cta-skills/commit/8328271286e5c5e50e61cb386a453eeb13f2053e))
* **learn:** kb audit scope ([9ab362e](https://github.com/mattjenks/cta-skills/commit/9ab362eaf2a1a0770181e44dda9de26f04d927c3))
* **learn:** kb-audit and kb-fix for stale facts in the second brain ([7fa2996](https://github.com/mattjenks/cta-skills/commit/7fa2996b51b77e7ea740d99b77e67b08e299d7b2))
* **learn:** kb-audit skill ([27868ed](https://github.com/mattjenks/cta-skills/commit/27868ede346f6042c93b154f96c2e3e7b63a9ed7))
* **learn:** kb-fix skill ([4de479a](https://github.com/mattjenks/cta-skills/commit/4de479ac249c692d36068b0113866cd51fc3bba1))
* **learn:** rules drift in the rot audit ([457d70f](https://github.com/mattjenks/cta-skills/commit/457d70fae143ab9995bc177ad796bc1b1acffacc))
* **learn:** rules drift ledger ([0565286](https://github.com/mattjenks/cta-skills/commit/05652866e58810ab03203ad10ea843a6755fdf4d))
* **learn:** rules drift scope ([540e7a8](https://github.com/mattjenks/cta-skills/commit/540e7a8ee865956c83b4deb7b9003b9c9c53a3de))
* **learn:** rules-drift audit for rules files and personal skills ([e70b4a3](https://github.com/mattjenks/cta-skills/commit/e70b4a3b732b842d3c3561a864e37aa9ea5addd2))
* **learn:** rules-drift skill ([c02c7dd](https://github.com/mattjenks/cta-skills/commit/c02c7dd5fc173c257bf9cf8b87405eaafbf26c47))
* **learn:** stale facts in the rot audit ([2a7b606](https://github.com/mattjenks/cta-skills/commit/2a7b606e4f65609527899e4891bb706347ed3c8d))
* **learn:** weekly task runs rules drift ([a66b678](https://github.com/mattjenks/cta-skills/commit/a66b67858c089c33deb681acacef5569cebf265b))
* **learn:** weekly task runs the kb audit first ([8676397](https://github.com/mattjenks/cta-skills/commit/8676397757f906b34debb1e9a2a537022a55a9ae))


### Bug Fixes

* **learn:** disambiguate kb audit fingerprint keys ([853ccad](https://github.com/mattjenks/cta-skills/commit/853ccade01721c73dbdb7d7214b1b46579e962e0))
* **learn:** drift issue survives an overflowing evidence line ([0d73329](https://github.com/mattjenks/cta-skills/commit/0d73329e3a4f9cdda2268d1bf61644ee0c36af38))
* **learn:** evidence tracked check asks the confining root ([ce62476](https://github.com/mattjenks/cta-skills/commit/ce62476eb66bed2baedfb401208ee088f2fd07d8))
* **learn:** fact issue text keeps the evidence date parentheses ([27d0076](https://github.com/mattjenks/cta-skills/commit/27d0076f9bf8abaf91cc1a5450755b86daa213b8))
* **learn:** kb audit evidence dates, roots and search scope ([741a7bc](https://github.com/mattjenks/cta-skills/commit/741a7bcd7434b3afdd62de697aab26baf0234606))
* **learn:** kb-audit evals describe record --input ([d0e6f56](https://github.com/mattjenks/cta-skills/commit/d0e6f56dcd9664a942537fd2d7e046a984ccebcd))
* **learn:** kb-audit judges in a read-only plugin agent ([4182b59](https://github.com/mattjenks/cta-skills/commit/4182b598389fde80923a49cbd05c8a9c425f29d7))
* **learn:** kb-fix after-count and symlink bound ([5003d87](https://github.com/mattjenks/cta-skills/commit/5003d872f91fafad472cfc837b3068579c2aa2ec))
* **learn:** kb-fix maps paths into the worktree and names the PR repo ([cc4653f](https://github.com/mattjenks/cta-skills/commit/cc4653f2a08a7959ec277bfc5edef603601fbc1f))
* **learn:** kb-fix worktree reuse and step order ([3b35bda](https://github.com/mattjenks/cta-skills/commit/3b35bdab427a7215036b74dc332e45ce0842cf57))
* **learn:** keep memory text out of the kb-audit parent ([083136b](https://github.com/mattjenks/cta-skills/commit/083136b7f9df831c78dba4251cb479799e387550))
* **learn:** pin symlink skip in kb audit scope ([6013461](https://github.com/mattjenks/cta-skills/commit/60134615931e187ea2aeaad044d37e645dd99118))
* **learn:** record reads the audit results from a file ([4ccf2e5](https://github.com/mattjenks/cta-skills/commit/4ccf2e5b616059b5e867729075f934d9beb1d960))
* **learn:** rules drift checks carried rows and quotes only this run ([dab58bf](https://github.com/mattjenks/cta-skills/commit/dab58bf9f3cb0ef8b781247170e681c1bee02bf3))
* **learn:** rules drift downgrades an unplain evidence path to unclear ([1b6fd36](https://github.com/mattjenks/cta-skills/commit/1b6fd36f5317b56b6783caa73fcab27afa0d5d8f))
* **learn:** rules drift rot item only takes drift fingerprints ([29d6e7e](https://github.com/mattjenks/cta-skills/commit/29d6e7e2c1a17702e2e3af580a7d12a17d7143db))
* **learn:** rules drift skips file names that are not plain ([fa9e148](https://github.com/mattjenks/cta-skills/commit/fa9e14821c3915cc5f243eccdabe29c487c61f34))
* **learn:** stable kb audit fingerprints and evidence rule ([98b77f2](https://github.com/mattjenks/cta-skills/commit/98b77f2c60ae6bd74d928cb7f380b5e0a994254f))
* **learn:** validate kb audit evidence fields ([8d67ece](https://github.com/mattjenks/cta-skills/commit/8d67ece4e8e0411fd172ef2b84b58cfa8d13b083))

## [0.4.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.3.0...learn-v0.4.0) (2026-11-27)


### Features

* **learn:** act on rot audit items from the reports pane ([969dbdb](https://github.com/mattjenks/cta-skills/commit/969dbdb70bf8c21c00ee85c75f14fd2e63741d8e))
* **learn:** decide accepts and dismisses rot items ([6abac91](https://github.com/mattjenks/cta-skills/commit/6abac91d087e645551322240f7f26f758df953df))
* **learn:** decisions are logged locally, with no knowledge-base PR ([4bc3b25](https://github.com/mattjenks/cta-skills/commit/4bc3b256c5234ca1dc6dfc3b258d30f895a448ab))
* **learn:** reports pane accepts and dismisses rot items ([511daae](https://github.com/mattjenks/cta-skills/commit/511daaee4c7191453e3a1ebda30eba6fbfb388d2))
* **learn:** rot items get IDs and stable fingerprints, full list, dismissed ones hidden ([55692be](https://github.com/mattjenks/cta-skills/commit/55692be0a21b134a8978a07b558b8bfa006697f8))


### Bug Fixes

* **learn:** a repo skill's fingerprint names its GitHub repo ([e9182d1](https://github.com/mattjenks/cta-skills/commit/e9182d1c588ca7c1e279db99979657b634e04a15))
* **learn:** file every repo-local rot item only in a private fallback ([61d789d](https://github.com/mattjenks/cta-skills/commit/61d789de6500e13ae1c4b1f8c904771228933d3b))
* **learn:** keep a broken-skill fingerprint stable across plugin updates ([6d83e6a](https://github.com/mattjenks/cta-skills/commit/6d83e6a8a603bd204ae5153e9e2abe8b74fc5a6c))
* **learn:** name the file a rot issue is about ([50d2905](https://github.com/mattjenks/cta-skills/commit/50d29051f9c77b4a8bffc0874cb4517ddea4046a))
* **learn:** prometheus freshness reads the newest sample in the week ([4bc946b](https://github.com/mattjenks/cta-skills/commit/4bc946b1647e58b6975ff8c10b19a2c2685187c7))
* **learn:** stale-rules check skips emails, bare file names and missing folders ([23211ee](https://github.com/mattjenks/cta-skills/commit/23211eed9725c86c876796be177ba294e1b5b4e4))

## [0.3.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.2.0...learn-v0.3.0) (2026-11-26)


### Features

* **learn:** cta-reports pane reads the local reports folder ([881d7e5](https://github.com/mattjenks/cta-skills/commit/881d7e5be9eb410e050aedaf852106479d3a3d90))
* **learn:** optional email delivery with a local record ([d93450f](https://github.com/mattjenks/cta-skills/commit/d93450fdb405f2057009af8348bbe0bfb4386c0b))
* **learn:** reports_dir config for local reports ([7000e84](https://github.com/mattjenks/cta-skills/commit/7000e84ca504f0f36d999905b068bb4115ba3867))
* **learn:** weekly reports live locally, email is an optional reminder ([08266cf](https://github.com/mattjenks/cta-skills/commit/08266cfbd70aa3c4111167d2dd17cbe8db546487))
* **learn:** write weekly reports to a local folder, no PR ([5ab75bd](https://github.com/mattjenks/cta-skills/commit/5ab75bd64e2b06a29b7c93c5ce8383c982048cb5))


### Bug Fixes

* **learn:** name the fallback result and assert red next week ([0345b2a](https://github.com/mattjenks/cta-skills/commit/0345b2ac5c210930b0a47b30923b18a6bd1290b6))

## [0.2.0](https://github.com/mattjenks/cta-skills/compare/learn-v0.1.0...learn-v0.2.0) (2026-11-25)


### Features

* **learn:** cta-reports pane to decide recommendations ([01fc0ec](https://github.com/mattjenks/cta-skills/commit/01fc0ecac838fd2f5d0a40696d7fa2cbd72a46da))
* **learn:** decide skill files issues and logs decisions ([5da9130](https://github.com/mattjenks/cta-skills/commit/5da9130bc34a18a946fd87f37750192408b8ea32))
* **learn:** deliver skill with config recipient and fallback ([486991e](https://github.com/mattjenks/cta-skills/commit/486991e1d560b7c474826fe8373692a79d139028))
* **learn:** gather the week from Prometheus and Loki ([6b07227](https://github.com/mattjenks/cta-skills/commit/6b0722744b13ee3fa918ad7fec1b8d2974ae2a6a))
* **learn:** plugin scaffold and [learn] config ([09e435a](https://github.com/mattjenks/cta-skills/commit/09e435adc5330b02c18555e1acdb67341e28bb67))
* **learn:** report model with markdown, HTML and JSON views ([110a136](https://github.com/mattjenks/cta-skills/commit/110a1367239befa1444349ff10cc46c4ca1a6fd3))
* **learn:** report skill ([c471eb1](https://github.com/mattjenks/cta-skills/commit/c471eb132c3894143d81ea1cd5e3f8493553a039))
* **learn:** rot checks for skills, connectors, rules and permissions ([0ecffa0](https://github.com/mattjenks/cta-skills/commit/0ecffa0ee21d1eb25da343577afd3c494799cd84))
* **learn:** schedule skill using desktop scheduled tasks ([ceda15d](https://github.com/mattjenks/cta-skills/commit/ceda15d5be7d71213a5781b472ae9a03b34eacc9))
* **learn:** signals and capped recommendation candidates ([5f06d96](https://github.com/mattjenks/cta-skills/commit/5f06d96fad7a6c62e8f5a5e6ca14c88d5989e7bb))
* **learn:** weekly skill-learning report, decide, deliver and schedule ([64dc805](https://github.com/mattjenks/cta-skills/commit/64dc8050c27516b385d6310beeefe7dfd966af3c))
* **telemetry:** learn decisions panel ([9a50e4f](https://github.com/mattjenks/cta-skills/commit/9a50e4f1bcee5d6762f0058579c4fcf41e93f4de))


### Bug Fixes

* **learn:** attribute tool failures to skills by session ([8de26b9](https://github.com/mattjenks/cta-skills/commit/8de26b93dffd11ace7ecf9e37be708d06ef36e14))
* **learn:** decide sets up the worktree before filing and ignores inherited gitleaks config ([475a0fa](https://github.com/mattjenks/cta-skills/commit/475a0fa493fa850b1d1f6fda06356bff208f62a8))
* **learn:** decide tests run without a real gitleaks ([397947d](https://github.com/mattjenks/cta-skills/commit/397947d94098c7919b71cb7c1a1c59d86b63d6df))
* **learn:** decisions reach the next report, and the decisions branch restarts after its PR merges ([24077e4](https://github.com/mattjenks/cta-skills/commit/24077e4fb2ee6b403a6eaa36a3e0e42b0410fc99))
* **learn:** delivery record never writes the live kb checkout ([079b345](https://github.com/mattjenks/cta-skills/commit/079b3452e1fa694b4ae1f52d00880c54b2d75ec8))
* **learn:** delivery record reaches the next report ([bae2869](https://github.com/mattjenks/cta-skills/commit/bae28699768b85bab4bf0a8db8583ebd89fdee0e))
* **learn:** exact backlog duplicate match ([9dd6ae6](https://github.com/mattjenks/cta-skills/commit/9dd6ae630ac709ec3144f3f3437fe63b6da3885b))
* **learn:** exclude work organizations instead of allow-listing ([572687c](https://github.com/mattjenks/cta-skills/commit/572687c1404430569f03928b6f3d27bd36efaac6))
* **learn:** missing Loki data is no data, and one skill's counts are not doubled across orgs ([2e106b3](https://github.com/mattjenks/cta-skills/commit/2e106b3421a26c7bec1fd865213ccc52ee31f9c7))
* **learn:** read failures from tool_result, use exact Grafana panel titles ([6c2df9d](https://github.com/mattjenks/cta-skills/commit/6c2df9dbfa8e9fc0d92900c73cef17e396ccc5fe))
* **learn:** report render paths, backlog overflow and link guard ([b4e6235](https://github.com/mattjenks/cta-skills/commit/b4e6235b1f3aff06c6b5a94316ae24f24c40c9b3))
* **learn:** report skill steps in executable order ([fc068ba](https://github.com/mattjenks/cta-skills/commit/fc068ba22f3ef7c888bff84be2a300382be1c205))
* **learn:** sanitize enforces the S1 name, path and line rules ([809eafd](https://github.com/mattjenks/cta-skills/commit/809eafd8630bbbba54eae6339e024cde67676229))
* **learn:** schedule eval cases are one YAML document ([3d2b37c](https://github.com/mattjenks/cta-skills/commit/3d2b37c3ece1e0da2b9612ccd2d24decc35f3415))
* **learn:** use max_over_time for cost and tokens, drop dead code ([a9358fa](https://github.com/mattjenks/cta-skills/commit/a9358fae8a8021ab3009ef4ea7289b4cccdc5ad3))

## 0.1.0

* Initial scaffold: plugin manifest and `[learn]` config loader.
