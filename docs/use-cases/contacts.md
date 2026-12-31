# Find and add contacts

Ask Claude for a phone number or an address, and add a new person without leaving your session. Google Contacts
stays the one place that holds the details.

**Plugin:** `contacts`. It needs macOS and Claude Code 2.1.295 or later.

## Before you start

```text
/plugin install contacts@cta
```

Then sign in to Google once, in your own terminal. The [sign-in steps](../../plugins/contacts/README.md#sign-in)
take you through it.

## A typical day

| You want to | Say | Skill |
|---|---|---|
| Find a person | "do I have Sam in my contacts?" | `/contacts:find` |
| Get their details | "what's Sam's address?" | `/contacts:find` |
| Add a person | "add Sam Example, phone 555 010 0101" | `/contacts:update` |
| Label them | "label Sam Example as a customer" | `/contacts:update` |
| Number them | "give Sam Example a customer number" | `/contacts:update` |

## What to expect

- When more than one person matches, Claude asks which one.
- A partial name asks too: "Dan" does not stand for "Dana" without your yes.
- Before a change, Claude Code shows every value and waits for Allow or Deny.
- At the first lookup of a session, macOS asks before the sign-in is read. Do not choose Always Allow.
- When Google cannot be reached, Claude says so and carries on.

## More detail

[Contacts reference](../../plugins/contacts/README.md): sign-in, removal and config.
