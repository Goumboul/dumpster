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
OK : 1 table(s), 1000 ligne(s)
```

The exit code is `0` if the backup is good, `1` if not.

The first run can take a while, because Docker has to download the PostgreSQL
image.

## What it detects

- a corrupted or truncated dump
- a dump that restores fine but has no tables
- a dump with tables but no rows

## How it works

1. Starts a `postgres:19` container with no network access
2. Restores the dump with `pg_restore`
3. Counts the tables and the rows
4. Removes the container and its data, even if you press Ctrl+C

## Limits

- Only the custom format works for now (`pg_dump -Fc`)
- It checks that there is data, not that the data is correct or recent

## Next

- Check how old the data is
- Config file with the expected tables and row counts
- Restore time
