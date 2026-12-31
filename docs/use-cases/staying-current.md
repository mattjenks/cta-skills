# Keep your ideas fresh

Get one email with the articles, X posts and releases that matter to your work. CTA reads your sources each
morning and keeps what fits what you build and need.

**Plugins:** `monitor` and `research`, plus `core` to send the email.

## Before you start

1. Install the plugins:

   ```text
   /plugin install monitor@cta
   /plugin install research@cta
   ```

2. Connect the Gmail connector in Claude. It reads the newsletters and sends the digest.
3. Set up [your knowledge base and principles](assistant-setup.md). CTA scores articles against your open needs
   and your principles topics.

## Choose your sources

Add the ones you want to `~/.config/cta/config.toml`:

```toml
[owner]
email = "you@example.com"                    # where the digest goes

[monitor]
watch = ["obra/superpowers"]                 # GitHub repos to watch for releases

[monitor.newsletters]
senders = ["newsletter@example.com"]         # newsletters in your inbox

[[monitor.newsletters.feeds]]
name = "Example Labs"                      # the subheader in the digest
url = "https://example.com/feed.xml"       # RSS or Atom, https only

[[monitor.newsletters.people]]
name = "Ada Example"                         # X posts
handle = "ada_example"
```

X posts need a paid X API token in your macOS Keychain. Read
[X posts](../../plugins/monitor/README.md#x-posts) for the setup, the cost and the daily cap.

## Run it

| You want to | Run |
|---|---|
| Send a digest now | `/monitor:digest` |
| Send a digest now, with new articles and X posts | `/monitor:digest --newsletters` |
| Send one at 06:00 and 12:45 each day | `/monitor:schedule` |

The scheduled morning run looks for new articles and X posts. The afternoon run does not.

The digest shows:

- packages on their way and arrived, when [logistics](logistics.md) is installed
- print orders that need attention, under "Print orders", when [orders](orders.md) is installed
- new releases from the repos you watch
- unread articles, under "Today's research topics" and "Previous research topics"
- problems the run hit

## Use what you read

An article stays in the digest until you mark it read.

| You want to | Say | Skill |
|---|---|---|
| See what is waiting | "what's unread?" | `/research:search` |
| Know why an article was picked | "why was that article picked?" | `/research:search` |
| Clear it | "I read the agent memory one" | `/research:update` |
| Adopt a rule it suggests | "accept the rule from the evals article" | `/core:update-principles` |
| [Turn it into a project](software-development.md#phase-1-plan-what-to-build) | "I have an idea" | `/plan:brainstorm` |
| Watch another repo | "watch obra/superpowers" | `/monitor:releases` |

A suggested rule changes your principles only after you approve the exact text.

## More detail

- [Monitor reference](../../plugins/monitor/README.md): sources, limits, scoring and stored data.
- [Research reference](../../plugins/research/README.md): the article database.
