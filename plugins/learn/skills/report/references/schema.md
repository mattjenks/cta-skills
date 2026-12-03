# The `cta.learn.report` object

`report.py collect --date YYYY-MM-DD` prints one JSON object on one line and exits 0. It exits 2 only
when `--date` is not a valid date. A problem with the files is reported inside the object, never as
an exception.

| Key | Type | Meaning |
|---|---|---|
| `schema` | string | Always `cta.learn.report`. |
| `version` | integer | Always `1`. Bumped when a key changes meaning. |
| `ok` | boolean | True when the three rendered files exist, the JSON loads, its date matches and its status is valid. |
| `errors` | list of strings | Empty when `ok` is true; otherwise one short fixed line, never exception text. |
| `date` | string | The requested day, `YYYY-MM-DD`. |
| `status` | string or null | `green`, `amber` or `red`. Null when `ok` is false. |
| `headline` | string or null | The report headline on one line, at most 200 characters. Null when `ok` is false. |
| `subject` | string or null | Email subject: one line, at most 150 characters, with quotes, backticks, `$` and backslashes removed from the headline. Null when `ok` is false. |
| `recommendations` | integer or null | How many recommendations the report holds. Null when `ok` is false. |
| `html_path` | string or null | Absolute path of the rendered HTML. Null when `ok` is false. |
| `md_path` | string or null | Absolute path of the rendered markdown. Null when `ok` is false. |

The error lines are `no rendered report for <date>`, `report JSON for <date> is unreadable`,
`report JSON date is not <date>` and `report JSON status is not valid`.
