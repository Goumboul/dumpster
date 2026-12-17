from dumpcheck.config import DATABASE
from dumpcheck.container.process import run_checked

SYSTEM_SCHEMA_FILTER: str = (
    "n.nspname NOT IN ('pg_catalog', 'information_schema') "
    "AND n.nspname NOT LIKE 'pg_toast%'"
)


def quote_identifier(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def quote_literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def psql(name: str, sql: str) -> str:
    return run_checked(
        [
            "docker", "exec", name, "psql",
            "-X", "-A", "-t", "-F", "\t", "-v", "ON_ERROR_STOP=1",
            "-U", "postgres", "-d", DATABASE, "-c", sql,
        ],
        "cannot read the restored database",
    )


def list_tables(name: str) -> list[tuple[str, str]]:
    sql = (
        "SELECT n.nspname, c.relname FROM pg_catalog.pg_class c "
        "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
        f"WHERE c.relkind = 'r' AND {SYSTEM_SCHEMA_FILTER} ORDER BY 1, 2"
    )
    tables: list[tuple[str, str]] = []
    for line in psql(name, sql).splitlines():
        schema, table = line.split("\t", 1)
        tables.append((schema, table))
    return tables


def count_rows(name: str, schema: str, table: str) -> int:
    sql = f"SELECT count(*) FROM ONLY {quote_identifier(schema)}.{quote_identifier(table)}"
    return int(psql(name, sql).strip())
