# dumpster

Checks that your Postgres backup actually restores.

```bash
pipx install git+https://github.com/Goumboul/dumpster.git
dumpster backup.dump
```

It restores the dump in a throwaway Docker container, checks there is data in it, then deletes everything. Works with `pg_dump -Fc`, needs Docker and Python 3.11+.

In GitHub Actions:

```yaml
- uses: Goumboul/dumpster@v1
  with:
    dump: backup.dump
```

[All the options](docs/usage.md)
