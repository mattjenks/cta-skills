# contacts

Find a person in Google Contacts, read their current phone, email and address, and add a contact, a label or a
customer number. Each change waits for your Allow. The [use case](../../docs/use-cases/contacts.md) shows the
everyday steps.

Contact details stay in Google Contacts. The plugin keeps no database and writes no log file. It cannot delete a
contact, or edit a name, phone, email or address. It never reads contact notes.

## Needs

- macOS. The sign-in lives in your Keychain.
- [uv](https://docs.astral.sh/uv/) 0.5.26 or later on your `PATH`.
- Claude Code 2.1.295 or later. The hook that asks you before a change uses the `onFailure` setting, which needs
  that version.

## Install

```text
/plugin marketplace add mattjenks/cta-skills
/plugin install contacts@cta
```

## Skills

| Skill | What it does | Say |
|---|---|---|
| `/contacts:find` | Finds a person and reads their details. It changes nothing. | "what's Sam's number?" |
| `/contacts:update` | Adds a contact, a label or a customer number after your Allow. | "add Sam to my contacts" |

## Sign in

You do this once. Claude never sees these values, and the plugin never asks for your password.

1. Sign in to your browser with your personal Google Account.
2. Open the [Personal mode onboarding page](https://console.cloud.google.com/auth/overview/personal). Only the
   account that creates the app can sign in to it.
3. Under **Personal mode project**, choose **Create a new project**, or use a Personal mode project you have.
4. Choose the application type **Desktop app**.
5. Select **Use this client for an AI-powered agent**, because Claude is an AI agent.
6. Select the Terms of Service checkbox, then click **Continue**.
7. Leave the **OAuth client created** dialog open. You cannot see the full Client secret after you close it.
8. In another tab, open Google's [People API enable
   link](<https://console.cloud.google.com/apis/enableflow;apiid=people.googleapis.com>). Choose the same project
   and enable the API.
9. Run the sign-in command below in your own terminal.
10. Paste the Client ID and the Client secret when the terminal asks. The secret does not show as you paste.
11. In the browser page that opens, choose the same account and allow access to your contacts.
12. Wait for `Signed in.` in the terminal. Then close the Google dialog.

The sign-in command:

```bash
scripts="$(ls -td ~/.claude/plugins/cache/cta/contacts/*/ | head -1)scripts"
uv tool run --isolated --python ">=3.12" python "${scripts}/contacts_signin.py"
```

Run it in this form. It keeps uv apart from the project in your current folder.
Code in a project's `.venv`, or in an environment that `VIRTUAL_ENV` or `CONDA_PREFIX` names, does not run.
One exception: uv trusts the environment in `CONDA_PREFIX` when `CONDA_DEFAULT_ENV` is `base`.

Do not run the sign-in from a terminal where a downloaded project's environment is active.

The sign-in asks for one permission, `https://www.googleapis.com/auth/contacts`. It gives no access to your mail,
calendar or files. It also allows deleting contacts, and the plugin has no code that does.

## No billing

Never link a billing account to this project. If a page asks for a card, stop there. A request over Google's limit
then fails, and the lookup says it is unavailable.

## The Keychain question

The sign-in is one Keychain item: service `cta-contacts`, account `google`. The plugin writes it to no file. macOS
asks you at the first contact request of each Claude Code session.

Allow it for that one time. Do not choose Always Allow: it removes the question for every program that uses the
same Keychain tool.

## The question before a change

Claude Code shows each value on its own line and waits for Allow or Deny. A Deny writes nothing. The question comes
from a plugin hook, so turning the plugin's hooks off turns the question off.

## When it stops working

The answer says to run the sign-in command again. A sign-in ends after six months without use, or when you remove
the app's access.

## To remove it

1. Open <https://myaccount.google.com/permissions>.
2. Choose the app you made and remove its access.
3. Delete the Keychain item in your own terminal:

```bash
security delete-generic-password -s cta-contacts -a google
```

## Config

In `~/.config/cta/config.toml`, or the file that `CTA_CONFIG` names:

```toml
[contacts]
customer_label = "Customer"   # the label for a person you sell to
```

## For other plugins

[references/contract.md](references/contract.md) lists what to send and what comes back.
