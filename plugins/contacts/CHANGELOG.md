# Changelog

## [0.2.0](https://github.com/mattjenks/cta-skills/compare/contacts-v0.1.0...contacts-v0.2.0) (2026-12-31)


### Features

* **contacts:** add the contacts server ([10ecf2a](https://github.com/mattjenks/cta-skills/commit/10ecf2a57ca95ec334ab5352ba792ac79974b019))
* **contacts:** add the find and update skills (task 7) ([b5a7009](https://github.com/mattjenks/cta-skills/commit/b5a7009e0f5aa156aab6c8db47682c8179c45214))
* **contacts:** add the Google adapter ([e0232c8](https://github.com/mattjenks/cta-skills/commit/e0232c8f00b176553f3aae7aa8c457ff45c5d439))
* **contacts:** add the matching and identity rules ([3460073](https://github.com/mattjenks/cta-skills/commit/3460073c9bed759104c0545f0dc6baf71ea2b934))
* **contacts:** add the one-time sign-in ([5327270](https://github.com/mattjenks/cta-skills/commit/53272704127473503021b6dc8388b098dc88abc6))
* **contacts:** ask before each contact write ([7972cb2](https://github.com/mattjenks/cta-skills/commit/7972cb28fcde2ba5967df57152dfbce21d3ca159))
* **contacts:** find and update people in Google Contacts ([f4cb07d](https://github.com/mattjenks/cta-skills/commit/f4cb07d2fa8381f4df0755565896024510f2b1ee))


### Bug Fixes

* **contacts:** collapse runs of spaces in values from Google ([6ffb055](https://github.com/mattjenks/cta-skills/commit/6ffb0551b5b249bfbaec25f305a121d61433bb55))
* **contacts:** drop a signed-out sign-in after a follow-up read (task 4) ([d63dbc3](https://github.com/mattjenks/cta-skills/commit/d63dbc30fa4b9df2e4c8fc3843593c34931b8b0d))
* **contacts:** drop only Latin, Greek and Cyrillic accents from names (task 1) ([7590ca3](https://github.com/mattjenks/cta-skills/commit/7590ca3832f64f7cb67b7b443396ae4131456837))
* **contacts:** find a label asked with extra spaces, and say what the launch settings cover ([fe3dead](https://github.com/mattjenks/cta-skills/commit/fe3dead9581169cfa29ece144e314b45da1cb997))
* **contacts:** follow a number past a changed ID and refuse blank letters (task 1) ([35f9180](https://github.com/mattjenks/cta-skills/commit/35f918089c968002a74937ae6dfd4ef16da09d7b))
* **contacts:** keep vowel signs inside their word (task 1) ([cebec4b](https://github.com/mattjenks/cta-skills/commit/cebec4bbf08bef00f141e8f9d8f51e55c4f7835f))
* **contacts:** run the sign-in apart from the current folder's Python ([964bbb1](https://github.com/mattjenks/cta-skills/commit/964bbb19b90f52786c38b67b733416e0df80276d))
* **contacts:** start every script through uv's tools, apart from the project ([2f89b85](https://github.com/mattjenks/cta-skills/commit/2f89b853cb167a725be78038169c264cacde25a8))
* **contacts:** start the server and hook apart from the project's Python ([2ddca9a](https://github.com/mattjenks/cta-skills/commit/2ddca9a91e1fade9fb0b96ef144794282fabbee2))
* **contacts:** wait after the search warm-up before searching ([5d0005a](https://github.com/mattjenks/cta-skills/commit/5d0005a952dae3ce7aecc1a36653ff9f72eed595))

## 0.1.0 — matching and identity rules

- Rules that match a name to a contact, and find a linked person again after a rename or a merge.
- A server that finds and reads people in Google Contacts, and adds a contact, a label or a customer number.
- A one-time sign-in, run in your own terminal, that keeps the sign-in in the Keychain.
- A prompt that shows each value and waits for your Allow before every change.
- The `/contacts:find` skill, which reads a person's details and changes nothing.
- The `/contacts:update` skill, which adds a contact, a label or a customer number.
