# dumpster

Your backup isn't a backup until you've restored it.

`pg_restore` can exit with code 0 on a dump that contains no tables at all.
dumpster restores your PostgreSQL dump in a throwaway Docker container, checks
that there is really something inside, then deletes everything.

## Requirements

- Python 3.10+
- Docker

No need to install PostgreSQL on your machine.

## Usage

```bash
git clone https://github.com/Goumboul/dumpster.git
cd dumpster
python3 main.py backup.dump
```

```
OK: 1 table(s), 1000 row(s)
```

The exit code is `0` if the backup is good, `1` if not.

The first run can take a while, because Docker has to download the PostgreSQL
image.

## Freshness

```bash
python3 main.py backup.dump --fresh public.orders.created_at --max-age-hours 24
```

```
OK: 1 table(s), 1000 row(s)
Freshness: newest value is 0.0 h old (limit 24 h)
```

The check fails if the newest value of the column is older than the limit, if
the column is missing or is not a `date`, `timestamp` or `timestamptz`, if it
holds only `NULL`, or if its newest value is in the future. Both options must be
used together.

## What it detects

- a corrupted or truncated dump
- a dump that restores fine but has no tables
- a dump with tables but no rows

## How it works

1. Starts a PostgreSQL container (`postgres:19` by default) with no network access
2. Restores the dump with `pg_restore`
3. Counts the tables and the rows
4. Removes the container and its data, even if you press Ctrl+C

## Other images

By default the dump is restored in `postgres:19`. For a database that uses an
extension, pass an image that contains it. For example, a PostgreSQL 17 database
that uses pgvector:

```bash
python3 main.py backup.dump --image pgvector/pgvector:pg17
```

## Tests

```bash
python3 -m unittest -v
```

The tests need Docker. They create their dumps in a disposable container, never
in the repository, and check that no container is left behind.

## Limits

- Only the custom format works for now (`pg_dump -Fc`)
- It checks that there is data, not that the data is correct
- Dates without a time zone (`date`, `timestamp`) are read as UTC, so their age can be off by a few hours
- The image must have the same major version as the `pg_dump` that made the dump, or a newer one
- With Docker installed from snap, dumps outside your home directory (for example in `/tmp`) can be invisible to `docker cp`; move them under your home directory

## Next

- Config file with the expected tables and row counts
- Restore time
