# Commands the quote skill runs

Run each as `uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" ...`. Every argument value is in single
quotes. `logi.py <command> --help` lists every option. Prices are `$12.40` or `~$12.40`.

## Record an estimate

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" quote add --carrier 'usps' --service 'Ground Advantage' --price '~$9.35' --estimate --days '4' --from-zip '90210' --to-zip '10001' --weight-oz '32' --dims '12x9x4' --source-url 'https://www.example.com/rates'
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" quote add --carrier 'ups' --service 'Ground' --price '~$14.20' --estimate --days '3' --from-zip '90210' --to-zip '10001' --weight-oz '32' --dims '12x9x4'
```

## List

```
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" quote list
uv run --script "${CLAUDE_PLUGIN_ROOT}/scripts/logi.py" quote list --last '5'
```
