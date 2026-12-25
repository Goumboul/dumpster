from dumpcheck.config import DATABASE
from dumpcheck.container.process import run_checked
from dumpcheck.errors import CheckError

PSQL_OPTIONS: list[str] = [
    "psql", "-X", "-A", "-t", "-F", "\t", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", DATABASE,
]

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
        ["docker", "exec", name, *PSQL_OPTIONS, "-c", sql],
        "cannot read the restored database",
    )


def psql_script(name: str, script: str) -> str:
    return run_checked(
        ["docker", "exec", "-i", name, *PSQL_OPTIONS, "-f", "-"],
        "cannot read the restored database",
        stdin=script,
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


def count_rows(name: str, tables: list[tuple[str, str]]) -> dict[tuple[str, str], int]:
    if not tables:
        return {}
    script = "".join(
        f"SELECT count(*) FROM ONLY {quote_identifier(schema)}.{quote_identifier(table)};\n"
        for schema, table in tables
    )
    lines = psql_script(name, script).splitlines()
    if len(lines) != len(tables):
        raise CheckError("cannot count the rows: unexpected output from the restored database")
    return {key: int(line) for key, line in zip(tables, lines)}


def list_partitions(name: str) -> dict[tuple[str, str], list[tuple[str, str]]]:
    sql = (
        "SELECT n.nspname, pc.relname, ln.nspname, lc.relname "
        "FROM pg_catalog.pg_class pc "
        "JOIN pg_catalog.pg_namespace n ON n.oid = pc.relnamespace "
        "LEFT JOIN LATERAL pg_catalog.pg_partition_tree(pc.oid) pt "
        "ON pt.isleaf AND pt.relid <> pc.oid "
        "LEFT JOIN pg_catalog.pg_class lc ON lc.oid = pt.relid AND lc.relkind = 'r' "
        "LEFT JOIN pg_catalog.pg_namespace ln ON ln.oid = lc.relnamespace "
        f"WHERE pc.relkind = 'p' AND {SYSTEM_SCHEMA_FILTER}"
    )
    partitions: dict[tuple[str, str], list[tuple[str, str]]] = {}
    for line in psql(name, sql).splitlines():
        parent_schema, parent_table, leaf_schema, leaf_table = line.split("\t")
        leaves = partitions.setdefault((parent_schema, parent_table), [])
        if leaf_table:
            leaves.append((leaf_schema, leaf_table))
    return partitions
