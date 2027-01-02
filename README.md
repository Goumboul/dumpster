# dumpster

[![Tests](https://github.com/Goumboul/dumpster/actions/workflows/test.yml/badge.svg)](https://github.com/Goumboul/dumpster/actions/workflows/test.yml)

A backup you have never restored is not a backup.

dumpster restores your PostgreSQL dump (`pg_dump -Fc`) in a throwaway Docker
container, checks that it contains tables and rows, optionally checks that the
data is recent, then deletes the container and its data.

## Requirements

- Python 3.11+
- Docker

PostgreSQL does not need to be installed on your machine.

## Example

A dump that restores with data:

```bash
python3 main.py backup.dump
```

```
OK: 1 table(s), 1000 row(s)
Restore: 0.2 s
```

A dump that restores with no table:

```bash
python3 main.py empty.dump
```

```
Restore: 0.2 s
Error: invalid restore: no table outside system schemas
```

A corrupted dump:

```bash
python3 main.py corrupted.dump
```

```
Error: pg_restore failed. Possible cause: unreadable file or not in custom format. Original error:
pg_restore: error: could not read from input file: end of file
```

A restore slower than the limit set with `--max-restore-seconds` (the limit is
set low here to force the failure):

```bash
python3 main.py backup.dump --max-restore-seconds 0.001
```

```
Restore: 0.2 s
Error: restore too slow: 0.2 s (limit 0.001 s)
```

`Restore` is the time `pg_restore` took inside the container. It does not
include starting the container or downloading the image. It is shown when the
restore finishes, even if a later check fails.

The exit code is `0` when the check passes and `1` when it fails.

The first run can take a while, because Docker has to download the PostgreSQL
image.

## Used in

EpiTrello (private school project) runs dumpster in CI on every backup check.
The check takes a `pg_dump -Fc` of a freshly migrated and seeded database, then
runs dumpster on it with the image of the source database and a freshness rule:

```bash
docker exec "$CONTAINER" pg_dump -Fc -U "$DB_USER" -d "$DB" >"$DUMP"
python3 "$DUMPSTER_DIR/main.py" "$DUMP" --image "$IMAGE" \
  --fresh public.Card.createdAt --max-age-hours 24
```

The `--fresh` option is there for a specific trap. After `prisma migrate deploy`,
the `_prisma_migrations` table already holds a row, so a dump taken before any
data was inserted still has a table with rows and passes the plain check. Here
is that dump, reproduced with a `Card` row whose `createdAt` is `NULL`.

Without `--fresh`, it passes:

```
OK: 2 table(s), 2 row(s)
Restore: 0.2 s
```

With `--fresh public.Card.createdAt --max-age-hours 24`, it fails:

```
Restore: 0.2 s
Error: invalid restore: no non-NULL value in public.Card.createdAt
```

On a dump where `Card.createdAt` is set to `now()`, the same `--fresh` check
passes:

```
OK: 2 table(s), 2 row(s)
Restore: 0.2 s
Freshness: newest value is 0.0 h old (limit 24 h)
```

## Options

| Option | Description |
| --- | --- |
| `file.dump` | Dump in custom format (`pg_dump -Fc`) to check |
| `--fresh schema.table.column` | Column that must contain a recent value. Must be a `date`, `timestamp` or `timestamptz`. Must be used with `--max-age-hours` |
| `--max-age-hours N` | Maximum age of the newest value of `--fresh`, in hours. Must be used with `--fresh` |
| `--image IMAGE` | PostgreSQL image to restore into. Default: `postgres:19` |
| `--config FILE` | TOML file listing the tables to check and their minimum row count. See [Table rules](#table-rules) |
| `--max-restore-seconds N` | Maximum time `pg_restore` may take, in seconds. Decimals are accepted. The check fails if the restore takes longer |
| `--json` | Print the result as one JSON object on stdout. See [JSON output](#json-output) |

The `--fresh` check fails if the column is missing or has the wrong type, if it
holds only `NULL`, if its newest value is older than the limit, or if its newest
value is in the future.

## Table rules

`--config FILE` checks that the tables listed in a TOML file exist and have at
least a minimum number of rows. Tables that are not listed are not checked.

```toml
[tables]
"public.users" = { min_rows = 1 }
"public.orders" = { min_rows = 100 }
```

- Each table is written `"schema.table"` and matched exactly, case included.
- A partitioned table can be listed by its parent name; its rows are the sum of
  all its partitions. Listing a partition directly counts that partition alone.
- `min_rows` is required and must be an integer greater than or equal to 0.
  `min_rows = 0` only requires that the table exists.
- Row counts are exact (`count(*)`), not estimates. They are taken on the
  restored copy in the throwaway container, not on your database. dumpster
  already counts every table to check that the dump has rows, so `--config`
  adds no extra scan. On a very large table, that scan is the slowest part of
  the check.
- An invalid config file fails before Docker starts.

A passing check, with the example file in `examples/tables.toml`:

```bash
python3 main.py backup.dump --config examples/tables.toml
```

```
OK: 1 table(s), 1000 row(s)
Restore: 0.2 s
```

A failing check reports every problem at once. With this config:

```toml
[tables]
"public.users" = { min_rows = 1 }
"public.clients" = { min_rows = 5000 }
```

```
Restore: 0.2 s
Error: 2 checks failed:
  - table public.users: expected at least 1 row(s), table not found
  - table public.clients: expected at least 5000 row(s), found 1000
```

## JSON output

With `--json`, stdout holds one JSON object and nothing else. This covers success,
failure, invalid arguments, a missing file, Ctrl+C and SIGTERM. The exit code does not
change.

```bash
python3 main.py backup.dump --json
```

```
{"ok": true, "tables": 1, "rows": 1000, "restore_seconds": 0.162, "freshness_hours": null, "failures": []}
```

- All keys are always present. A value that was not measured is `null`: for
  example `restore_seconds` is `null` when the restore failed.
- `failures` has one message per failed check, in the order the checks ran.
- `freshness_hours` is set only when the `--fresh` check passes.
- Times are rounded to 3 decimals.

## GitHub Action

dumpster is also a GitHub Action. It runs on `ubuntu-latest`, which already has
Docker. Add a step after the step that creates the dump:

```yaml
- uses: Goumboul/dumpster@v1
  with:
    dump: backup.dump
    fresh: public.orders.created_at
    max-age-hours: 24
```

The step fails when the check fails, like the command line does. Each input
maps to the option of the same name, without the `--`:

| Input | Option | Required |
| --- | --- | --- |
| `dump` | `file.dump` | yes |
| `fresh` | `--fresh` | no, needs `max-age-hours` |
| `max-age-hours` | `--max-age-hours` | no, needs `fresh` |
| `image` | `--image` | no |
| `config` | `--config` | no |
| `max-restore-seconds` | `--max-restore-seconds` | no |

An input left empty is not passed to dumpster, so the default applies.

`dump` and `config` are paths relative to the root of the repository. The dump
must already exist when the step runs: create it in an earlier step with
`pg_dump -Fc`, or check it out. It must be in custom format.

`@v1` follows the latest `v1.x.y` release. Use `@v1.3.0` to pin an exact
release, or a full commit SHA if your workflow must not change without review.

## Installation

With [pipx](https://pipx.pypa.io):

```bash
pipx install git+https://github.com/Goumboul/dumpster.git
dumpster backup.dump
```

The examples in this README use `python3 main.py`. With pipx, use `dumpster`
instead. `examples/tables.toml` is only in the repository, so write your own
config file.

Or run it from a clone:

```bash
git clone https://github.com/Goumboul/dumpster.git
cd dumpster
python3 main.py backup.dump
```

## How it works

1. Starts a PostgreSQL container (`postgres:19` by default) with no network access
2. Restores the dump with `pg_restore`
3. Counts the tables and the rows, and runs the `--fresh` check if asked
4. Removes the container and its data, even if you press Ctrl+C

## Limits

dumpster proves that a backup restores, that it contains tables and rows, and
(with `--fresh`) that a column holds a recent value. It does not prove that the
data is correct.

- Only the custom format works (`pg_dump -Fc`)
- Dates without a time zone (`date`, `timestamp`) are read as UTC, so their age can be off by a few hours
- The image must have the same major version as the `pg_dump` that made the dump, or a newer one
- With Docker installed from snap, dumps outside your home directory (for example in `/tmp`) can be invisible to `docker cp`; move them under your home directory

## Other images

For a database that uses an extension, pass an image that contains it. For
example, a PostgreSQL 17 database that uses pgvector:

```bash
python3 main.py backup.dump --image pgvector/pgvector:pg17
```

## Tests

```bash
python3 -m unittest -v
```

The tests need Docker. They create their dumps in a disposable container, never
in the repository, and check that no container is left behind.

## License

MIT. See [LICENSE](LICENSE).
